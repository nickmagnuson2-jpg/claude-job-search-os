"""A log row absorbs the networking entry it was written from, even with no company (Fable F1, 91e8feeb).

The tools' own writers leave this pair for every confirmed send to a contact with no roster
company: networking_write writes the heading "### Name" (no company), draft_capture writes the
row with company "—". Neither file carries the capture id, so the pair is recognised by the
strongest evidence the files hold: the same full recipient name, the same date, the same
channel. That is NOT company matching: a blank company still matches nothing in the reply join,
in people counts and in any absorption that lacks that evidence. Names are placeholders."""
import json
import subprocess
import sys

import pytest

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402

HEAD = ("| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n")


def row(date="2026-01-07", who="Ann Lo", company="—", channel="email", status="Sent"):
    return f"| {date} | cold-outreach | {channel} | {who} | {company} | Hi | {status} | none |\n"


def net(entries, heading="### Ann Lo"):
    return "## Interaction Log\n\n" + heading + "\n\n" + "".join(
        f"#### {d} | {t} | Hi\n\n" for d, t in entries)


@pytest.mark.parametrize("company", ["—", "-", ""])
def test_the_writers_pair_is_one_send(company):
    got = osd.sends(HEAD + row(company=company), net([("2026-01-07", "email (outbound)")]))
    assert [s["source"] for s in got] == ["outreach-log"]


def test_the_pair_is_one_send_whatever_case_or_spacing_the_name_has():
    got = osd.sends(HEAD + row(who="ann  LO"), net([("2026-01-07", "email (outbound)")]))
    assert len(got) == 1


@pytest.mark.parametrize("kw,entry", [
    ({"date": "2026-01-08"}, ("2026-01-07", "email (outbound)")),      # a day apart
    ({"channel": "linkedin"}, ("2026-01-07", "email (outbound)")),     # another channel
    ({"who": "Ann"}, ("2026-01-07", "email (outbound)")),              # first name only
])
def test_without_that_evidence_a_blank_company_absorbs_nothing(kw, entry):
    got = osd.sends(HEAD + row(**kw), net([entry]))
    assert [s["source"] for s in got] == ["outreach-log", "networking.md"]


def test_a_blank_company_row_and_a_named_company_entry_stay_two_sends():
    """One side named is not the writers' pair (and not a match): still two sends."""
    got = osd.sends(HEAD + row(), net([("2026-01-07", "email (outbound)")], "### Ann Lo — Acme"))
    assert len(got) == 2


def test_each_entry_is_absorbed_once():
    rows = HEAD + row() + row()
    got = osd.sends(rows, net([("2026-01-07", "email (outbound)")]))
    assert [s["source"] for s in got] == ["outreach-log", "outreach-log"]
    got = osd.sends(HEAD + row(), net([("2026-01-07", "email (outbound)"), ("2026-01-07", "email (outbound)")]))
    assert [s["source"] for s in got] == ["outreach-log", "networking.md"]


def test_a_two_way_entry_the_row_absorbs_makes_it_replied():
    got = osd.sends(HEAD + row(), net([("2026-01-07", "email (two-way)")]))
    assert [(s["source"], s["status"]) for s in got] == [("outreach-log", "Replied")]


def test_the_reply_join_still_refuses_a_blank_company():
    """Absorbing its own entry does not make the contact joinable: a later inbound entry under
    the company-less heading is not the reply to the company-less row."""
    import outreach_metrics as om
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n| --- | --- | --- | --- | --- | --- | --- |\n"
           "| 2026-01-07 | cold-outreach | email | Ann Lo | — | Hi | Sent |\n")
    n = net([("2026-01-07", "email (outbound)"), ("2026-01-09", "email (inbound)")])
    res = om.compute(out, n, [], __import__("datetime").date(2026, 1, 20))
    assert res["totals"]["touches"] == 1 and res["totals"]["replied"] == 0


def test_every_consumer_counts_the_pair_once(tmp_path):
    write_fixture(tmp_path, "data/outreach-log.md", HEAD + row())
    # An unrelated inbound entry keeps the reply split's source check from reading it as empty.
    write_fixture(tmp_path, "data/networking.md", net([("2026-01-07", "email (outbound)")])
                  + "### Zed Other — Co\n\n#### 2026-01-08 | email (inbound) | hi\n")
    write_fixture(tmp_path, "data/job-pipeline.md",
                  "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
                  "| --- | --- | --- | --- | --- | --- | --- | --- |\n")

    def run(name, *a):
        r = subprocess.run([sys.executable, str(TOOLS_DIR / name), "--repo-root", str(tmp_path), *a],
                           capture_output=True, text=True, encoding="utf-8")
        return r.stdout
    assert json.loads(run("conversations_metric.py", "--target-date", "2026-01-11"))["outreach_sent"]["counts"]["30d"] == 1
    assert json.loads(run("outreach_metrics.py", "--target-date", "2026-01-11"))["totals"]["touches"] == 1
    assert json.loads(run("outreach_pending.py", "--target-date", "2026-01-11"))["recent_outreach"]["sent"] == 1
    assert "sends 1 email sends 1" in run("outreach_reply_split.py", "--mature-before", "2026-01-11")
    import scorer_eval
    labeled = [r for r in scorer_eval.resolve_contact_outcomes(tmp_path) if r["label"] != scorer_eval.UNLABELED]
    assert len(labeled) == 1
