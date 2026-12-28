"""detect_stale_routed: which routed emails are noise, and the guards against over-firing.

Ported 2026-09-02 from tools/test_act_classify_stale.py, which pytest never collected --
a PASS/FAIL-counter script ending in sys.exit(). One test per behaviour so a failure names
the behaviour instead of printing it to stdout.

WHAT IT GUARDS (2026-06-02). Two classes of routed email are noise: a transactional
notification (a booking confirmation, an application receipt) and a duplicate intro to a
company already engaged in the pipeline. Both are auto-deletable. The risk is not missing
one -- it is deleting something real, so the false-positive guards below carry as much
weight as the detections: a company only at Researching stage may be genuinely new, a
short single-word company name matches coincidental prose, and the transactional
signatures are gmail-only so ordinary notes are never touched.

All fixture people and companies are the repo's fictional cast. Greenhouse, Y Combinator
and cal.com are generic vendor platforms, public-safe per the audit-pii boundary.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import act_classify as ac  # noqa: E402


def _repo(pipeline_rows: str = "", networking: str = "") -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "data").mkdir()
    (d / "data" / "job-pipeline.md").write_text(
        "# Pipeline\n\n| Company | Role | Stage | Date Added | Notes |\n"
        "|---|---|---|---|---|\n" + pipeline_rows, encoding="utf-8")
    (d / "data" / "networking.md").write_text(networking, encoding="utf-8")
    return d


def _gmail(subject: str, sender: str, body: str = "Some content.") -> str:
    return (f"# Email: {subject}\n\n> **From:** {sender}\n"
            f"> **Date:** Tue, 02 Jun 2026 13:45:37 -0700\n\n"
            f'<email-content source="gmail" sanitized="true">\n{body}\n</email-content>\n')


def reason(content: str, repo: Path):
    r = ac.detect_stale_routed(content, repo)
    return r["reason"] if r else None


@pytest.fixture
def engaged():
    return _repo("| Northwind | FDAS | Phone Screen | 2026-06-02 | x |\n")


# --- transactional notifications --------------------------------------------

@pytest.mark.parametrize("subject,sender,body", [
    ("Candidate Vibe Check - Robin between Northwind and Nick",
     "Jordan Lee <hello@cal.com>", "Your event has been scheduled"),
    ("Your application for Vertex - Deployment Strategist",
     "Y Combinator <workatastartup@ycombinator.com>",
     "Your application to Vertex has been received."),
], ids=["booking-confirmation", "application-receipt"])
def test_transactional_notifications_are_detected(engaged, subject, sender, body):
    assert reason(_gmail(subject, sender, body), engaged) == "transactional_notification"


@pytest.mark.parametrize("subject", [
    "Your event has been scheduled",
    "Your event has been scheduled.",
    "Your application has been received",
    "Your application was submitted.",
    "Your application to Acme has been received",
    "Your application for Chief of Staff was received by Acme",
    "Application received",
    "Application received for Chief of Staff",
    "Application submitted!",
    "Invitation: Intro call @ Tue Jun 2",
])
def test_a_receipt_subject_alone_goes_to_the_approval_table(engaged, subject):
    """The sender is no known service, so the user decides and the file stays (3518.F4). A
    known contact or company does not make such a mail stale either."""
    mail = _gmail(subject, "Northwind <no-reply@example.com>")
    known = _repo("| Northwind | FDAS | Phone Screen | 2026-06-02 | x |\n", "no-reply@example.com")
    for repo in (engaged, known):
        assert reason(mail, repo) is None
    assert reason(_gmail(subject, "Cal <hello@cal.com>"), engaged) == "transactional_notification"


@pytest.mark.parametrize("subject", [
    "Your event has been scheduled for Tuesday",
    "Your event has been scheduled; please reply with accommodations",
    "Your event has been scheduled: 30 minute call, can you confirm?",
    "Your interview has been scheduled",
    "Your onsite has been scheduled for Tuesday",
    "A call with the hiring manager has been scheduled",
    "Your application received an update",
    "Your application received by Acme - next steps",
    "Application received, can you talk on Tuesday?",
    "Application received: please pick a time",
    "You have been invited to interview at Acme",
    "Jordan, you have been invited to the next round",
    "Question about the application received last week",
])
def test_recruiting_mail_with_receipt_words_is_left_alone(engaged, subject):
    """/act deletes a stale file without asking, so mail that may need an answer stays (G001)."""
    assert reason(_gmail(subject, "Jordan Sample <jordan@example.com>"), engaged) is None


# --- duplicate intro to an already-engaged company --------------------------

def test_an_intro_to_an_engaged_pipeline_company_is_a_duplicate(engaged):
    c = _gmail("Nick & Robin (Northwind): referred on Talentbridge",
               "Casey Morgan <casey.morgan@talentbridge.com>",
               "I want to introduce you to Robin at Northwind.")
    assert reason(c, engaged) == "company_already_in_pipeline"


# --- false-positive guards: deleting something real is the expensive error ---

def test_an_intro_at_researching_stage_is_left_alone():
    """Researching is not engagement -- that intro may be the thing that moves it."""
    early = _repo("| Northwind | FDAS | Researching | 2026-06-02 | x |\n")
    c = _gmail("Nick & Robin (Northwind): referred on Talentbridge",
               "Casey Morgan <casey.morgan@talentbridge.com>", "intro")
    assert reason(c, early) is None


def test_a_company_outside_the_pipeline_is_left_alone(engaged):
    c = _gmail("Intro to someone at Foobar Industries", "X <x@example.com>", "intro")
    assert reason(c, engaged) is None


def test_a_short_company_name_matching_ordinary_prose_is_left_alone():
    """A one-word company name is a substring of innocent sentences; matching it would
    delete real mail."""
    short = _repo("| Pens | Ops | Applied | 2026-06-02 | x |\n")
    assert reason(_gmail("Re: your pens are ready", "X <x@example.com>", "hi"), short) is None


def test_the_transactional_signatures_are_gmail_only(engaged):
    """A plain note saying 'has been scheduled' is not a booking confirmation."""
    assert reason("# Note\n\nReminder: the offsite has been scheduled for Friday.\n",
                  engaged) is None


# --- the pre-existing signal still fires ------------------------------------

def test_a_sender_already_in_networking_is_still_detected():
    net = _repo("", networking="Contact: jane@known.com logged 2026-05-01\n")
    assert reason(_gmail("Hello", "Jane <jane@known.com>", "hi"),
                  net) == "sender_already_in_networking"


# --- the company of a Greenhouse embed link is in for=, not in the path (G005) ---

EMBED = "https://boards.greenhouse.io/embed/"


@pytest.mark.parametrize("url,slug", [
    (EMBED + "job_app?for=acme&token=123", "acme"),
    (EMBED + "job_app?token=123&for=acme", "acme"),
    (EMBED + "job_board?for=acme", "acme"),
    ("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1", "acme"),
    (EMBED + "job_app?token=123", ""),
    (EMBED + "job_app", ""),
    ("https://boards.greenhouse.io/Embed/job_app?for=acme", "acme"),
    ("https://boards.greenhouse.io/acme/jobs/123", "acme"),
    ("https://boards.greenhouse.io/embedded-systems/jobs/123", "embedded-systems"),
    ("https://jobs.lever.co/acme/1234", "acme"),
])
@pytest.mark.parametrize("text", ["{}", "See {} today", "[ad]({})", "<{}>"],
                         ids=["bare", "in-a-sentence", "markdown", "angle"])
def test_the_company_slug_of_a_job_ad_link(url, slug, text):
    assert ac._extract_ats_company(text.format(url))[0] == slug


@pytest.mark.parametrize("query,expected", [
    ("?for=northwind&token=1", "company_already_in_pipeline"),
    ("?for=acme&token=1", None),
    ("?token=1", None),
])
def test_an_embed_link_is_stale_only_for_its_own_company(query, expected):
    repo = _repo("| Northwind | Ops | Applied | 2026-06-02 | embedded team |\n")
    assert reason("Job: " + EMBED + "job_app" + query + "\n", repo) == expected
