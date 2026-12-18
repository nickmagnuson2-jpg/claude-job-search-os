"""Every outreach consumer is RUN on one adversarial fixture and must agree with sends().

Round 4 of the Q314 b review (Q322 a, 2026-12-18). The guards before this one read the
consumers' source text for banned names. A consumer that re-implemented a rule under another
name passed them, so this file runs each consumer (the way it is run: its command line, or the
function its callers use) on the same two logs and compares what it reports with what
outreach_sends.sends() holds, and with a count written down here by hand (the oracle), so a
change to sends() cannot move every consumer and the test together.

The fixture holds one case of each class the review found:
  - a status cell with a note ("Sent 11:39 AM + resume attached", "Replied, call set"), a
    doubled space ("No  reply"), and a legacy "Pending" row (not a send);
  - a contact with NO company in both files (it matches nothing, so its inbound entry is not
    the reply to its row, and its own entry is its own send);
  - a bracketed alias ("Acme (BrandX)" in the log, "BrandX" in networking.md);
  - live-conversation entry types that the old second vocabulary did not list;
  - an entry under a separator heading and under a "## " section (nobody's).
Names and companies are placeholders.
"""
import json
import re
import subprocess
import sys
from datetime import date

import pytest

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402

TARGET = date(2026, 1, 11)   # a Sunday; the week is 2026-01-05 .. 2026-01-11

OUTREACH = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-01-05 | cold-outreach | email | Sam Example | Acme Corp | Intro | Sent | none |
| 2026-01-05 | follow-up | email | Lee Sample | Beta Inc | Re: hi | Replied, call set | none |
| 2026-01-06 | draft-email | email | Robin Test | Gamma | Note | Drafted | none |
| 2026-01-06 | cold-outreach | email | Kim Demo | Delta | Hello | Sent 11:39 AM + resume attached | none |
| 2026-01-07 | follow-up | email | Pat Demo | Delta | Nudge | No  reply | none |
| 2026-01-07 | follow-up | linkedin | Max Probe | Epsilon | Ping | Pending | none |
| 2026-01-08 | cold-outreach | email | Ann Lo |  | Hi | Sent | none |
| 2026-01-08 | cold-outreach | email | Bea Row | Acme (BrandX) | Hi | Sent | none |
"""

NETWORKING = """\
# Networking

## Interaction Log

### Sam Example — Acme Corp

#### 2026-01-05 | email (outbound) | Intro

#### 2026-01-07 | email (inbound) | answered

### Ann Lo

#### 2026-01-09 | email (outbound) | Hi again

#### 2026-01-10 | email (inbound) | answered someone else

### Bea Row — BrandX

#### 2026-01-10 | email (inbound) | answered

### Rae Rec — Zeta

#### 2026-01-06 | recruiter call (two-way) | intro call

#### 2026-01-06 | onsite (outbound) | visit set

#### 2026-01-06 | call + text (outbound) | call then a text

#### 2026-01-07 | visit (two-way) | on site

#### 2026-01-07 | recruiter screen (outbound) | screen

#### 2026-01-07 | phone (outbound) | phone

#### 2026-01-11 | text (outbound) | a text

### ---

#### 2026-01-09 | email (inbound) | under a separator: nobody's

### Pat Demo — Delta

#### 2026-01-10 | email (inbound) | a late answer to a thread already judged No reply

### Kim Demo — Delta

#### 2026-01-06 | email (outbound) | Hello

## Notes

#### 2026-01-09 | email (inbound) | under a section heading: nobody's
"""

# The oracle, counted by hand. Sends: six log rows with a send status (Sam, Lee, Kim, Pat, Ann,
# Bea; Robin is Drafted and Max is Pending) plus two networking-only sends (Ann's 01-09 email,
# which no row stands for because a row with no company absorbs nothing, and Rae's 01-11 text).
# Sam's and Kim's 01-05/01-06 entries are absorbed by their rows. Rae's calls, onsite, visit,
# screen and phone entries are live conversations, not sends.
SENDS = 8
EMAIL_SENDS = 7
SEND_PEOPLE = {"Sam Example", "Lee Sample", "Kim Demo", "Pat Demo", "Ann Lo", "Bea Row", "Rae Rec"}
# Replied: Lee (her status says so), Sam (an inbound entry after her send), Bea (inbound entry
# at "BrandX", the alias of her row's company). Not Ann: her row and her inbound entry both
# have no company. Not Kim: the inbound entry sits under a section heading, nobody's. Not Pat:
# "No reply" is a judgement already made: Pat's later inbound entry does not override it.
REPLIED = 3
LIVE_ENTRIES_IN_WEEK = 6    # recruiter call, onsite, call + text, visit, recruiter screen, phone
REPLY_ENTRIES_IN_WEEK = 6   # Sam, Ann, Bea and Pat inbound, Rae call and visit (two-way)


@pytest.fixture
def root(tmp_path):
    write_fixture(tmp_path, "data/outreach-log.md", OUTREACH)
    write_fixture(tmp_path, "data/networking.md", NETWORKING)
    write_fixture(tmp_path, "data/job-pipeline.md",
                  "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
                  "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
    (tmp_path / "coaching" / "progress").mkdir(parents=True)
    return tmp_path


def _run(name, root, *args, ok=(0,)):
    r = subprocess.run([sys.executable, str(TOOLS_DIR / name), "--repo-root", str(root), *args],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode in ok, (name, r.returncode, r.stderr)
    return r.stdout


def test_the_oracle_matches_sends():
    got = osd.sends(OUTREACH, NETWORKING)
    assert len(got) == SENDS
    assert {p for s in got for p in osd.recipients(s["recipient"])} == SEND_PEOPLE
    assert sum(1 for s in got if s["channel"].lower() == "email") == EMAIL_SENDS


# ---------------------------------------------------------------------------
# Send counts: every consumer reports the oracle.
# ---------------------------------------------------------------------------

def test_conversations_metric_counts_the_sends(root):
    out = json.loads(_run("conversations_metric.py", root, "--target-date", "2026-01-11"))
    assert out["outreach_sent"]["counts"]["30d"] == SENDS


def test_outreach_metrics_counts_the_sends_and_the_replies(root):
    out = json.loads(_run("outreach_metrics.py", root, "--target-date", "2026-01-11"))
    assert out["totals"]["touches"] == SENDS
    assert out["totals"]["replied"] == REPLIED


def test_outreach_pending_counts_the_sends_and_the_replies(root):
    out = json.loads(_run("outreach_pending.py", root, "--target-date", "2026-01-11"))
    assert out["recent_outreach"]["sent"] == SENDS
    assert out["recent_outreach"]["replied"] == REPLIED
    # Awaiting lists: only outreach-log rows, only open ones. Kim (Sent, 5 days) is overdue,
    # Pat (No reply, 4 days) is awaiting; Ann (Sent, 3 days, under the threshold) is neither;
    # no networking-only send (Ann's 01-09 email, Rae's text) is listed.
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["Kim Demo"]
    assert [e["name"] for e in out["awaiting_response"]] == ["Pat Demo"]
    # Nine days later every open row is overdue, and a networking-only send (Ann's 01-09 email
    # is eleven days old) is still never listed: Ann appears once, for her log row.
    late = json.loads(_run("outreach_pending.py", root, "--target-date", "2026-01-20"))
    assert [e["name"] for e in late["awaiting_response_overdue"]] == ["Kim Demo", "Pat Demo", "Ann Lo"]
    assert late["awaiting_response"] == []


def test_day_check_counts_the_sends_and_reads_one_vocabulary(root):
    out = json.loads(_run("day_check.py", root, "--target-date", "2026-01-11", "--json", ok=(0, 1)))
    assert out["counts"]["sends"]["week"] == SENDS
    # The calls are the live-conversation entries the send rule leaves out: no entry is both.
    assert out["counts"]["calls"]["week"] == LIVE_ENTRIES_IN_WEEK
    # The entries under "### ---" and under "## Notes" are nobody's: not replies.
    assert out["counts"]["replies"]["week"] == REPLY_ENTRIES_IN_WEEK


def test_outreach_reply_split_counts_the_sends_and_the_replies(root):
    out = _run("outreach_reply_split.py", root, "--mature-before", "2026-01-11")
    assert f"sends {SENDS} email sends {EMAIL_SENDS}" in out
    assert f"email touch-level {REPLIED}/{EMAIL_SENDS}" in out, out


def test_outreach_monthly_series_counts_the_sends_and_the_replies(root):
    out = _run("outreach_monthly_series.py", root, "--end", "2026-01-31")
    assert re.search(rf"^2026-01 \| {SENDS} \|", out, re.M), out
    assert "cold sent 4, replied 2" in out and "fu sent 2, replied 1" in out, out


def test_outreach_monthly_series_reply_latency_joins_the_alias_and_not_the_blank(root):
    """(c): Sam (2 days), Bea (alias, 2 days) and Pat (3 days) have a dated reply; Ann has none."""
    out = _run("outreach_monthly_series.py", root, "--end", "2026-01-31")
    assert re.search(r"^2026-01 \| 3 \| 2(\.0)? \| 5$", out, re.M), out


def test_outreach_status_says_sent_for_exactly_the_people_sends_holds(root):
    log = str(root / "data" / "outreach-log.md")
    sent = set()
    for who in SEND_PEOPLE | {"Robin Test", "Max Probe"}:
        out = _run_status(who, log)
        if out["sent"]:
            sent.add(who)
    assert sent == SEND_PEOPLE


def test_outreach_status_sees_a_networking_only_send(root):
    out = _run_status("Rae Rec", str(root / "data" / "outreach-log.md"))
    assert out["sent"] is True and out["resolution"] == "exact"


def test_outreach_status_reads_the_reply_an_absorbed_two_way_entry_made(tmp_path):
    """A row that absorbs a two-way entry reads Replied, as in every other reader."""
    log = ("| Date | Skill | Channel | Recipient | Company | Summary | Status | Artifact |\n"
           "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
           "| 2026-01-05 | follow-up | email | Lee Sample | Beta Inc | hi | Sent | none |\n")
    net = ("## Interaction Log\n### Lee Sample — Beta Inc\n"
           "#### 2026-01-05 | email (two-way) | thread\n")
    write_fixture(tmp_path, "data/outreach-log.md", log)
    write_fixture(tmp_path, "data/networking.md", net)
    out = _run_status("Lee Sample", str(tmp_path / "data" / "outreach-log.md"))
    assert out["latest_status"] == "Replied" and out["awaiting_reply"] is False


def _run_status(who, log):
    r = subprocess.run([sys.executable, str(TOOLS_DIR / "outreach_status.py"), "--recipient", who,
                        "--log", log], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode in (0, 3), (who, r.returncode, r.stdout, r.stderr)
    return json.loads(r.stdout)


def test_scorer_eval_labels_the_sends_and_the_replies(root):
    import scorer_eval
    rows = scorer_eval.resolve_contact_outcomes(root)
    labeled = [r for r in rows if r["label"] != scorer_eval.UNLABELED]
    assert len(labeled) == SENDS
    assert sum(1 for r in labeled if r["label"] == scorer_eval.POSITIVE) == REPLIED
    assert sorted(r["entity"] for r in rows if r["label"] == scorer_eval.UNLABELED) == [
        "Max Probe", "Robin Test"]


def test_todo_daily_metrics_lists_the_sends_of_a_day(root, capsys):
    import todo_daily_metrics as tdm
    todos = ("# To-Dos\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n\n"
             "## Completed\n\n| Task | Priority | Completed | Notes |\n|---|---|---|---|\n")
    (root / "output").mkdir()
    n = 0
    for d in range(5, 12):
        today = date(2026, 1, d)
        tdm._run(todos, "", "## Active\n", NETWORKING, OUTREACH, "", root / "output", root, today)
        n += len(json.loads(capsys.readouterr().out)["outreach_sent_today"])
    assert n == SENDS


# ---------------------------------------------------------------------------
# The class, not the instance: the consumers follow sends() and nothing else.
# Each consumer is handed a sends() that returns a record the logs do not hold; if it still
# reports the logs, it reads them itself.
# ---------------------------------------------------------------------------

FAKE = [{"date": "2026-01-06", "skill": "cold-outreach", "channel": "email",
         "recipient": "Zed Fake", "company": "Fakeco", "subject": "x", "status": "Sent",
         "source": "outreach-log", "artifact": "", "_line": 3}]


@pytest.fixture
def fake_sends(monkeypatch):
    import sys as _sys
    # Import every consumer BEFORE patching: a module first imported while sends is patched
    # would keep the fake for the rest of the session.
    import conversations_metric, day_check, outreach_metrics, outreach_monthly_series  # noqa: F401
    import outreach_pending, outreach_reply_split, outreach_status, scorer_eval  # noqa: F401
    import todo_daily_metrics  # noqa: F401
    monkeypatch.setattr(osd, "sends", lambda *a, **k: [dict(r) for r in FAKE])
    for mod in list(_sys.modules.values()):
        if mod is not osd and getattr(mod, "sends", None) is not None \
                and getattr(getattr(mod, "sends"), "__module__", "") == "outreach_sends":
            monkeypatch.setattr(mod, "sends", lambda *a, **k: [dict(r) for r in FAKE])


def test_every_in_process_consumer_follows_sends(root, fake_sends, capsys):
    import conversations_metric as cm
    import day_check
    import outreach_metrics as om
    import outreach_pending as op
    import outreach_status
    import scorer_eval
    import todo_daily_metrics as tdm
    assert cm.count_outreach(root / "data/outreach-log.md", TARGET,
                             root / "data/networking.md")["counts"]["30d"] == 1
    assert om.compute(OUTREACH, NETWORKING, [], TARGET)["totals"]["touches"] == 1
    res = op.parse_outreach_log(OUTREACH, TARGET, 30, 5, networking_content=NETWORKING)
    assert res["recent_outreach"]["sent"] == 1
    assert day_check.collect(root, TARGET)["counts"]["sends"]["week"] == 1
    assert [r["entity"] for r in scorer_eval.resolve_contact_outcomes(root)
            if r["label"] != scorer_eval.UNLABELED] == ["Zed Fake"]
    assert outreach_status.query_status(root / "data/outreach-log.md", "Zed Fake", None,
                                        None, None)[1]["sent"] is True
    assert outreach_status.query_status(root / "data/outreach-log.md", "Sam Example", None,
                                        None, None)[1]["sent"] is False
    todos = ("# To-Dos\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n\n"
             "## Completed\n\n| Task | Priority | Completed | Notes |\n|---|---|---|---|\n")
    (root / "output").mkdir()
    tdm._run(todos, "", "## Active\n", NETWORKING, OUTREACH, "", root / "output", root,
             date(2026, 1, 6))
    assert [o["name"] for o in json.loads(capsys.readouterr().out)["outreach_sent_today"]] == ["Zed Fake"]


def test_the_scripts_follow_sends(root, fake_sends, capsys):
    import outreach_monthly_series
    import outreach_reply_split
    outreach_reply_split.main(["--repo-root", str(root), "--mature-before", "2026-01-11"])
    assert "sends 1 email sends 1" in capsys.readouterr().out
    outreach_monthly_series.main(["--repo-root", str(root), "--end", "2026-01-31"])
    assert re.search(r"^2026-01 \| 1 \|", capsys.readouterr().out, re.M)


# ---------------------------------------------------------------------------
# F1 (Codex): a blank company matches nothing, in every join, not only in sends().
# ---------------------------------------------------------------------------

def test_a_blank_company_row_is_not_replied_by_a_blank_company_entry():
    import outreach_metrics as om
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n| --- | --- | --- | --- | --- | --- | --- |\n"
           "| 2026-01-01 | cold-outreach | email | Ann Lo |  | Hi | Sent |\n")
    net = "### Ann Lo\n#### 2026-01-02 | email (inbound) | yes\n"
    assert om.compute(out, net, [], TARGET)["totals"]["replied"] == 0


def test_a_company_that_matches_by_alias_joins_the_reply():
    import outreach_metrics as om
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n| --- | --- | --- | --- | --- | --- | --- |\n"
           "| 2026-01-01 | cold-outreach | email | Bea Row | Acme (BrandX) | Hi | Sent |\n")
    net = "### Bea Row — BrandX\n#### 2026-01-02 | email (inbound) | yes\n"
    assert om.compute(out, net, [], TARGET)["totals"]["replied"] == 1


def test_a_blank_company_is_its_own_person_for_a_count_of_people():
    rows = [{"recipient": "Ann Lo", "company": ""}, {"recipient": "Ann Lo", "company": ""},
            {"recipient": "Ann Lo", "company": "Acme"}, {"recipient": "Ann Lo", "company": "Acme Corp"}]
    ids = osd.person_ids(rows)
    assert len(set(ids)) == 3 and ids[2] == ids[3] and ids[0] != ids[1]


def test_closed_pipeline_company_suppresses_by_the_company_rule(tmp_path):
    """A pipeline "Acme Corp" in a closed stage suppresses "Acme" in the log, as the one
    company matcher says; a blank company is suppressed by nothing."""
    import outreach_pending as op
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n| --- | --- | --- | --- | --- | --- | --- |\n"
           "| 2026-01-01 | cold-outreach | email | Sam Example | Acme | Hi | Sent |\n"
           "| 2026-01-01 | cold-outreach | email | Ann Lo |  | Hi | Sent |\n")
    stages = {"acme corp": "Rejected", "": "Rejected"}
    res = op.parse_outreach_log(out, TARGET, 30, 5, pipeline_stages=stages)
    names = [e["name"] for e in res["awaiting_response_overdue"] + res["awaiting_response"]]
    assert names == ["Ann Lo"]


# ---------------------------------------------------------------------------
# F1 (Fable): one vocabulary for "a live conversation".
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["recruiter call (two-way)", "call + text (outbound)",
                                  "onsite (outbound)", "visit (two-way)",
                                  "recruiter screen (outbound)", "phone (outbound)",
                                  "zoom (outbound)", "lunch (two-way)", "in person (outbound)"])
def test_a_live_conversation_type_is_never_outreach_sent(kind):
    assert osd.entry_is_send(kind) is False


def test_the_send_rule_and_the_conversation_count_read_one_vocabulary():
    """Every type conversations_metric counts as a live conversation is a type the send rule
    refuses, and the reverse: no module keeps a second set."""
    import conversations_metric as cm
    import day_check
    assert cm.LIVE is osd.LIVE and day_check.LIVE is osd.LIVE
    for t in sorted(osd.LIVE):
        assert osd.entry_is_send(f"{t} (outbound)") is False, t
        assert osd.entry_is_send(f"{t} (two-way)") is False, t
    for t in ("email", "linkedin", "text", "imessage", "sms", "slack"):
        assert osd.entry_is_send(f"{t} (outbound)") is True, t


# ---------------------------------------------------------------------------
# F5/F14 (Fable): one status classifier, whitespace and the legacy open word included.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cell,want", [
    ("No  reply", "No reply"), ("  Sent\t11:39", "Sent"), ("Pending", None), ("Sentinel", None)])
def test_canonical_status_collapses_whitespace(cell, want):
    assert osd.canonical_status(cell) == want


@pytest.mark.parametrize("cell,want", [
    ("Sent", True), ("Sent 11:39 AM + resume", True), ("Drafted", True), ("Delivered", True),
    ("Replied", False), ("No reply", False), ("Closed", False), ("Bounced", False),
    ("Delivery unknown", False), ("", False)])
def test_is_unresolved_read_is_the_classifier_applied(cell, want):
    assert osd.is_unresolved_read(cell) is want


# ---------------------------------------------------------------------------
# The same class outside the outreach metrics: a contact matched to a pipeline company.
# ---------------------------------------------------------------------------

def test_networking_read_links_a_contact_by_the_company_rule():
    import networking_read as nr
    contacts = [{"name": "Ann Lo", "company": "Acme", "last_interaction": "2026-01-01"},
                {"name": "Bo Ma", "company": "", "last_interaction": "2026-01-01"}]
    index = {"acme corp": {"company": "Acme Corp", "stage": "Applied"},
             "": {"company": "", "stage": "Applied"}}
    got = {c["name"]: c["pipeline_link"] for c in nr.process_contacts(contacts, {}, index, TARGET)}
    assert got["Ann Lo"] == {"company": "Acme Corp", "stage": "Applied"}
    assert got["Bo Ma"] is None


def test_networking_followup_closes_a_contact_by_the_company_rule():
    import networking_followup as nf
    closed = {"acme corp": "2026-02-01", "": "2026-02-01"}
    assert nf.closed_date(closed, "Acme") == "2026-02-01"
    assert nf.closed_date(closed, "Acme Labs") == ""
    assert nf.closed_date(closed, "") == ""
