"""Tests for tools/outreach_pending.py"""
import textwrap
from datetime import date
from pathlib import Path

import pytest

from conftest import run_script


def write_fixture(tmp_path: Path, filename: str, content: str) -> None:
    dest = tmp_path / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(textwrap.dedent(content), encoding="utf-8")


def test_empty_outreach_log(tmp_path):
    """Script handles missing outreach log gracefully."""
    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--repo-root", str(tmp_path))
    assert result["awaiting_response"] == []
    assert result["awaiting_response_overdue"] == []
    assert result["recent_outreach"]["sent"] == 0


def test_no_reply_overdue_detected(tmp_path):
    """Entry with 'No reply' status older than threshold is flagged overdue."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | cold-outreach | email | Sarah Chen | Stripe | Hello | No reply |
        | 2026-02-25 | cold-outreach | linkedin | Jordan Lee | Acme AI | Hi | Drafted |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    # Sarah Chen: 16 days, No reply → overdue
    overdue_names = [e["name"] for e in result["awaiting_response_overdue"]]
    assert "Sarah Chen" in overdue_names

    # Jordan Lee: 1 day, Drafted → below threshold, not overdue
    assert "Sarah Chen" not in [e["name"] for e in result["awaiting_response"]]


def test_replied_not_awaiting(tmp_path):
    """Entries with 'Replied' status are not in awaiting lists."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-15 | cold-outreach | email | Jane Doe | Acme | Hello | Replied |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--repo-root", str(tmp_path))

    assert result["awaiting_response"] == []
    assert result["awaiting_response_overdue"] == []
    assert result["recent_outreach"]["replied"] == 1


def test_response_rate_calculation(tmp_path):
    """Response rate = Replied / Sent * 100 (replies per message sent)."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-20 | cold-outreach | email | A | Co1 | S1 | Replied |
        | 2026-02-20 | cold-outreach | email | B | Co2 | S2 | No reply |
        | 2026-02-20 | cold-outreach | email | C | Co3 | S3 | No reply |
        | 2026-02-20 | cold-outreach | email | D | Co4 | S4 | No reply |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--repo-root", str(tmp_path))

    assert result["recent_outreach"]["sent"] == 4
    assert result["recent_outreach"]["replied"] == 1
    # Rate = 1 replied / 4 sent * 100 = 25%
    assert result["recent_outreach"]["response_rate_percent"] == 25
    # Plausibility guard: no internal inconsistency on well-formed data.
    assert result["recent_outreach"]["sanity_warnings"] == []


def test_outside_lookback_excluded(tmp_path):
    """Entries older than lookback window are excluded."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2025-12-01 | cold-outreach | email | Old Contact | OldCo | Old msg | No reply |
        | 2026-02-25 | cold-outreach | email | New Contact | NewCo | New msg | Sent |
        | 2026-02-25 | cold-outreach | email | Draft Contact | NewCo | Not sent | Drafted |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--lookback-days", "30",
                        "--repo-root", str(tmp_path))

    # Only the new contact: the old row is outside the window, and a Drafted row was never
    # sent (outreach_sends, Q281 a; before 2026-12-17 this tool counted it as sent).
    assert result["recent_outreach"]["sent"] == 1


def test_cross_reference_networking_reply(tmp_path):
    """Outreach-log 'Sent' entry is treated as replied when networking.md has a later interaction."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | text | Sam Carter | Harbor Bikes | Coffee ask | Sent |
    """)

    write_fixture(tmp_path, "data/networking.md", """\
        ## Contacts

        | Name | Company | Role | Relationship | Added | Last Interaction | Email |
        | --- | --- | --- | --- | --- | --- | --- |
        | Sam Carter | Harbor Bikes | Owner | personal | 2026-04-07 | 2026-04-14 | — |

        ## Interaction Log

        ### Sam Carter — Harbor Bikes

        #### 2026-04-14 | text (inbound) | Sam replied. Call set for Friday 2026-04-17 at 2pm.

        **Follow-up:** 2026-04-17

        #### 2026-04-07 | text (outbound) | Sent a first text after a friend shared the number

        **Follow-up:** —
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-04-14",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    # Sam should NOT appear in awaiting lists — networking.md shows he replied on 2026-04-14
    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Sam Carter" not in all_awaiting
    # Should be counted as replied
    assert result["recent_outreach"]["replied"] == 1


def test_cross_reference_tolerates_name_and_company_drift(tmp_path):
    """Surname-suffix and company-parenthetical drift between the two files still
    reconciles; a same-first-name contact at a different company does not.

    Pins both halves of outreach_sends.same_contact (first name + the one company matcher): an
    exact-match key leaves the drifted contact stuck in awaiting_response, and a
    first-name-only key wrongly clears the other contact.
    """
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | email | Casey Doe | Acme (BrandX) | Coffee ask | Sent |
        | 2026-04-07 | cold-outreach | email | Casey Roe | OtherCo | Coffee ask | Sent |
    """)

    write_fixture(tmp_path, "data/networking.md", """\
        ## Interaction Log

        ### Casey Doe-Smith — Acme

        #### 2026-04-14 | email (inbound) | Casey replied. Call scheduled.

        **Follow-up:** —
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-04-16",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Casey Doe" not in all_awaiting
    assert "Casey Roe" in all_awaiting
    assert result["recent_outreach"]["replied"] == 1


def test_cross_reference_no_later_interaction(tmp_path):
    """Outreach-log 'Sent' is NOT treated as replied when networking.md interaction is same day or earlier."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | text | Sam Carter | Harbor Bikes | Coffee ask | Sent |
    """)

    write_fixture(tmp_path, "data/networking.md", """\
        ## Contacts

        | Name | Company | Role | Relationship | Added | Last Interaction | Email |
        | --- | --- | --- | --- | --- | --- | --- |
        | Sam Carter | Harbor Bikes | Owner | personal | 2026-04-07 | 2026-04-07 | — |

        ## Interaction Log

        ### Sam Carter — Harbor Bikes

        #### 2026-04-07 | text (outbound) | Sent a first text after a friend shared the number

        **Follow-up:** —
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-04-14",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    # Sam SHOULD still appear as overdue — no interaction after the outreach date
    overdue_names = [e["name"] for e in result["awaiting_response_overdue"]]
    assert "Sam Carter" in overdue_names


def test_closed_pipeline_company_suppressed(tmp_path):
    """Outreach to a company that is Closed in the pipeline is not 'awaiting' (but still counted)."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | follow-up | email | Casey Doe | ClosedCo | Quick one before Monday | No reply |
        | 2026-02-10 | cold-outreach | email | Active Person | LiveCo | Real ask | No reply |
    """)

    write_fixture(tmp_path, "data/job-pipeline.md", """\
        # Job Application Pipeline

        | Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | ClosedCo | Lead | Closed - they passed (door open) | 2026-02-05 | none | - | - | - |
        | LiveCo | Ops | Applied | 2026-02-10 | follow up | - | - | - |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    # ClosedCo is closed → suppressed from awaiting
    assert "Casey Doe" not in all_awaiting
    # LiveCo is active → still surfaces
    assert "Active Person" in all_awaiting
    # Both still counted as sent outreach (stats unchanged)
    assert result["recent_outreach"]["sent"] == 2


def test_midstring_declined_company_suppressed(tmp_path):
    """A company closed via a mid-string signal ('Founder intro complete (...) -
    declined') must also be suppressed from awaiting — the shared classifier catches
    it where the old prefix-only is_closed_stage would not. fable-audit Theme 2."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | follow-up | email | Casey Doe | ClosedCo | Nudge | No reply |
    """)
    write_fixture(tmp_path, "data/job-pipeline.md", """\
        # Job Application Pipeline

        | Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | ClosedCo | CoS | Founder intro complete (a CEO) - declined, no current fit | 2026-02-05 | none | - | - | - |
    """)
    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))
    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Casey Doe" not in all_awaiting
    assert result["recent_outreach"]["sent"] == 1  # still counted


def test_deprioritized_company_outreach_suppressed(tmp_path):
    """Deprioritized is backlog-active for the pipeline count, but for OUTREACH nagging
    a set-aside company is not an open loop — its threads are suppressed from awaiting
    (preserves the pre-refactor behavior of the old _CLOSED_STAGE_PREFIXES). Theme 2."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | follow-up | email | Casey Doe | PausedCo | Nudge | No reply |
    """)
    write_fixture(tmp_path, "data/job-pipeline.md", """\
        # Job Application Pipeline

        | Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | PausedCo | Lead | Deprioritized | 2026-02-05 | none | - | - | - |
    """)
    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))
    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Casey Doe" not in all_awaiting
    assert result["recent_outreach"]["sent"] == 1  # still counted in stats


def test_thank_you_not_awaiting(tmp_path):
    """A thank-you note (no reply expected) is not flagged as awaiting, even for an active company."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | follow-up | email | Jordan Sample | ActiveCo | Thanks for the time today — post-call thank-you | Sent |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Jordan Sample" not in all_awaiting


def test_graceful_close_not_awaiting(tmp_path):
    """A graceful-close message is not flagged as awaiting."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | follow-up | email | Alex Example | PassedCo | Re: the launch — graceful close after soft pass | Sent |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    all_awaiting = (
        [e["name"] for e in result["awaiting_response"]] +
        [e["name"] for e in result["awaiting_response_overdue"]]
    )
    assert "Alex Example" not in all_awaiting


def test_active_company_real_ask_still_awaiting(tmp_path):
    """Backward compat: a real ask to an active (or untracked) company still surfaces as awaiting."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | cold-outreach | email | Real Contact | SomeCo | Intro request — would love 20 min | No reply |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    overdue_names = [e["name"] for e in result["awaiting_response_overdue"]]
    assert "Real Contact" in overdue_names


def test_cross_reference_no_networking_file(tmp_path):
    """Script works normally when networking.md is missing (no cross-reference)."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | text | Sam Carter | Harbor Bikes | Coffee ask | Sent |
    """)

    result = run_script("outreach_pending.py",
                        "--target-date", "2026-04-14",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))

    # Without networking.md, Sam stays as Sent → overdue (7 days > 5 threshold)
    overdue_names = [e["name"] for e in result["awaiting_response_overdue"]]
    assert "Sam Carter" in overdue_names


# ---------------------------------------------------------------------------
# Direct pins of the pipeline-table reader (added 2026-10-24, before moving it onto
# pipe_read.parse_all_rows). Only cases where this reader and the shared rule agree.
# ---------------------------------------------------------------------------
_PIPE_HEADER = ("| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
                "|---|---|---|---|---|---|---|---|\n")


def _pipe_doc(*rows, archived=()):
    text = "# Job Pipeline\n\n## Active\n" + _PIPE_HEADER + "".join(r + "\n" for r in rows)
    if archived:
        text += "\n## Archived\n" + _PIPE_HEADER + "".join(r + "\n" for r in archived)
    return text


_SKIPPED_ROWS = (
    "|  | PM | Applied | 2026-02-01 | x | — | — | — |",
    "| Short | PM |",
)

import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import outreach_pending as _op  # noqa: E402


def test_parse_pipeline_stages_maps_lowercased_company_to_its_last_row_stage():
    content = _pipe_doc("| Acme | PM | Applied | 2026-02-01 | x | — | — | — |", *_SKIPPED_ROWS,
                        "| ACME | CoS | Closed - rejected | 2026-02-03 | — | — | — | — |",
                        "| Beta | PM | To Evaluate |")
    assert _op.parse_pipeline_stages(content) == {"acme": "Closed - rejected", "beta": "To Evaluate"}
    assert _op.parse_pipeline_stages("") == {}


def test_parse_pipeline_stages_skips_a_header_row_written_without_spaces():
    """BEHAVIOR CHANGE 2026-10-24 (moved onto pipe_read): '|Company|Role|Stage|...'
    used to come back as a company named 'company'."""
    content = ("## Active\n|Company|Role|Stage|Date Updated|Next Action|CV Used|Notes|URL|\n"
               "|---|---|---|---|---|---|---|---|\n| Acme | PM | Applied | 2026-02-01 | x | | | |\n")
    assert _op.parse_pipeline_stages(content) == {"acme": "Applied"}


def test_a_six_cell_row_without_status_is_not_read():
    """BEHAVIOR CHANGE 2026-10-24 (now read through outreach_read, which needs all
    seven cells): a row missing its Status cell used to be read as 'Drafted'."""
    from datetime import date
    content = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n|---|---|---|---|---|---|---|\n"
               "| 2026-02-01 | cold | email | Ann Example | Acme | Hi |\n")
    out = _op.parse_outreach_log(content, date(2026, 2, 28), 30, 7)
    assert out["awaiting_response_overdue"] == [] and out["awaiting_response"] == []


def test_a_closed_thread_leaves_every_awaiting_list(tmp_path):
    """Todo #120: 'Closed' is terminal. Counted as sent, never awaiting, even when the
    networking log shows no later interaction and the row is weeks old."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-01 | cold-outreach | email | Alex Example | Acme Corp | Hello | Closed |
        | 2026-02-20 | cold-outreach | email | Blair Sample | Beta Inc | Hi | Closed |
        | 2026-02-02 | cold-outreach | email | Casey Person | Gamma LLC | Hey | No reply |
    """)
    result = run_script("outreach_pending.py", "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5", "--repo-root", str(tmp_path))
    names = [e["name"] for e in result["awaiting_response"] + result["awaiting_response_overdue"]]
    assert names == ["Casey Person"]
    ro = result["recent_outreach"]
    assert (ro["sent"], ro["closed"], ro["no_reply"], ro["replied"]) == (3, 2, 1, 0)
    assert ro["sanity_warnings"] == []


# --- mutation pass 2026-10-30: outreach_pending survivors ----------------------------

_OP_HEAD = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
            "|---|---|---|---|---|---|---|\n")


def _op_log(*rows):
    return _OP_HEAD + "".join(r + "\n" for r in rows)


def test_parse_networking_interactions_ignores_entries_before_any_heading():
    from datetime import date
    text = "#### 2026-02-01 | email (inbound) | orphan\n### Ann Example — Acme\n#### 2026-02-03 | email (inbound) | x\n"
    assert _op.parse_networking_interactions(text).latest("Ann Example", "Acme") == date(2026, 2, 3)


def test_parse_networking_interactions_skips_an_impossible_date():
    text = "### Ann Example — Acme\n#### 2026-13-40 | email | bad\n"
    assert len(_op.parse_networking_interactions(text)) == 0


def test_is_closed_stage_delegates_to_the_shared_classifier():
    assert _op.is_closed_stage("Closed - rejected") is True
    assert _op.is_closed_stage("Applied") is False


def test_parse_outreach_log_works_without_the_optional_maps():
    from datetime import date
    out = _op.parse_outreach_log(_op_log("| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Sent |"),
                                 date(2026, 2, 28), 30, 7)
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["Ann Example"]


def test_rows_older_than_the_lookback_are_not_counted():
    from datetime import date
    out = _op.parse_outreach_log(_op_log(
        "| 2026-01-01 | cold | email | Old Contact | Acme | Hi | Sent |",
        "| 2026-02-20 | cold | email | New Contact | Beta | Hi | Sent |"), date(2026, 2, 28), 30, 7, _op.ReplyIndex([]), {})
    assert out["recent_outreach"]["sent"] == 1
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["New Contact"]


def test_an_unknown_status_is_counted_sent_and_nothing_else():
    from datetime import date
    out = _op.parse_outreach_log(_op_log("| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Bounced |"),
                                 date(2026, 2, 28), 30, 7, _op.ReplyIndex([]), {})
    assert out["recent_outreach"]["sent"] == 1 and out["recent_outreach"]["no_reply"] == 0
    assert out["awaiting_response"] == [] and out["awaiting_response_overdue"] == []


def test_no_reply_rows_split_by_threshold_and_sort_most_overdue_first():
    from datetime import date
    out = _op.parse_outreach_log(_op_log(
        "| 2026-02-26 | cold | email | Fresh One | Acme | Hi | No reply |",
        "| 2026-02-27 | cold | email | Fresh Two | Beta | Hi | No reply |",
        "| 2026-02-25 | cold | email | Fresh Three | Gamma | Hi | No reply |",
        "| 2026-02-10 | cold | email | Stale One | Delta | Hi | No reply |",
        "| 2026-02-01 | cold | email | Stale Two | Echo | Hi | No reply |"), date(2026, 2, 28), 30, 7, _op.ReplyIndex([]), {})
    assert [e["name"] for e in out["awaiting_response"]] == ["Fresh Three", "Fresh One", "Fresh Two"]
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["Stale Two", "Stale One"]
    assert out["recent_outreach"]["no_reply"] == 5


def test_sent_rows_under_the_threshold_are_not_overdue_and_overdue_sorts_most_first():
    from datetime import date
    out = _op.parse_outreach_log(_op_log(
        "| 2026-02-27 | cold | email | Fresh One | Acme | Hi | Sent |",
        "| 2026-02-10 | cold | email | Stale One | Beta | Hi | Sent |",
        "| 2026-02-01 | cold | email | Stale Two | Gamma | Hi | Sent |",
        "| 2026-02-15 | cold | email | Stale Three | Delta | Hi | Sent |"), date(2026, 2, 28), 30, 7, _op.ReplyIndex([]), {})
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["Stale Two", "Stale One", "Stale Three"]
    assert out["awaiting_response"] == []


def test_a_row_with_an_impossible_date_is_skipped_not_given_the_previous_date():
    from datetime import date
    out = _op.parse_outreach_log(_op_log(
        "| 2026-02-20 | cold | email | Ann Example | Acme | Hi | Sent |",
        "| 2026-13-40 | cold | email | Bad Date | Beta | Hi | Sent |"), date(2026, 2, 28), 30, 7, _op.ReplyIndex([]), {})
    assert out["recent_outreach"]["sent"] == 1
    assert [e["name"] for e in out["awaiting_response_overdue"]] == ["Ann Example"]


def test_delivered_row_is_awaiting_when_no_reply(tmp_path):
    """A Delivered row with no reply is still awaiting (MERGED item 4). It used to fall
    through every branch: counted as sent, never listed, never followed up."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | cold-outreach | email | Sarah Chen | Northwind Inc | Hello | Delivered |
    """)
    result = run_script("outreach_pending.py",
                        "--target-date", "2026-02-26",
                        "--days-threshold-overdue", "5",
                        "--repo-root", str(tmp_path))
    assert [e["name"] for e in result["awaiting_response_overdue"]] == ["Sarah Chen"]
    assert result["recent_outreach"]["replied"] == 0


# --- 289.F2: only a recorded reply counts ----------------------------------------------
# Every later dated networking entry used to count as the contact answering, so the owner's
# own follow-up, a note, or a draft (logged PLAIN until mark-sent) upgraded "Sent" to
# "Replied" and inflated the response rate /standup and /check show. The rule is
# tools/reply_classify.py's (owner ruling 2026-10-30): an (inbound) or (two-way) type, or
# the bare legacy "inbound". outreach_metrics imports this function, so both tools move.

@pytest.mark.parametrize("etype", ["email", "linkedin", "other", "note", "call", "text",
                                   "email-sent", "email (outbound)", "linkedin (outbound)"])
def test_an_entry_not_recorded_as_a_reply_does_not_count(etype):
    text = f"### Ann Example — Acme\n#### 2026-02-03 | {etype} | something\n"
    assert len(_op.parse_networking_interactions(text)) == 0


@pytest.mark.parametrize("etype", ["email (inbound)", "linkedin (two-way)", "inbound",
                                   "Email (Inbound)"])
def test_a_recorded_reply_counts(etype):
    from datetime import date
    text = f"### Ann Example — Acme\n#### 2026-02-03 | {etype} | they wrote back\n"
    assert _op.parse_networking_interactions(text).latest("Ann Example", "Acme") == date(2026, 2, 3)


def test_later_non_replies_neither_erase_nor_advance_the_reply_date():
    from datetime import date
    text = ("### Ann Example — Acme\n#### 2026-02-03 | email (inbound) | reply\n"
            "#### 2026-02-09 | email (outbound) | my nudge\n#### 2026-02-10 | email | draft\n")
    assert _op.parse_networking_interactions(text).latest("Ann Example", "Acme") == date(2026, 2, 3)


@pytest.mark.parametrize("later", ["email (outbound) | Bumped my coffee ask",
                                   "email | Draft of a second nudge, not yet sent"])
def test_my_own_later_message_does_not_turn_sent_into_replied(tmp_path, later):
    """289.F2 end to end: the owner's follow-up, or his draft logged plain, leaves the
    touch awaiting."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | email | Sam Carter | Harbor Bikes | Coffee ask | Sent |
    """)
    write_fixture(tmp_path, "data/networking.md", f"""\
        ## Interaction Log

        ### Sam Carter — Harbor Bikes

        #### 2026-04-12 | {later}
    """)
    result = run_script("outreach_pending.py", "--target-date", "2026-04-14",
                        "--days-threshold-overdue", "5", "--repo-root", str(tmp_path))
    assert result["recent_outreach"]["replied"] == 0
    awaiting = ([e["name"] for e in result["awaiting_response"]] +
                [e["name"] for e in result["awaiting_response_overdue"]])
    assert "Sam Carter" in awaiting


def test_a_send_status_with_a_note_is_upgraded_by_a_later_reply(tmp_path):
    """5.F1: outreach_pending reads "Sent 11:39 AM + resume" as unresolved, as replied() does."""
    write_fixture(tmp_path, "data/outreach-log.md", """\
        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-04-07 | cold-outreach | text | Sam Carter | Harbor Bikes | Coffee ask | Sent 11:39 AM + resume attached |
    """)
    write_fixture(tmp_path, "data/networking.md", """\
        ### Sam Carter — Harbor Bikes

        #### 2026-04-14 | text (inbound) | replied

        #### 2026-04-07 | text (outbound) | first text
    """)
    result = run_script("outreach_pending.py", "--target-date", "2026-04-14",
                        "--days-threshold-overdue", "5", "--repo-root", str(tmp_path))
    assert result["recent_outreach"]["replied"] == 1


def test_a_reply_under_an_archived_section_is_keyed_like_its_send():
    """6.F2: "### [ARCHIVED] Ann Lo — Iota" keys as ann|iota, not [archived]|iota."""
    net = "### [ARCHIVED] Ann Lo — Iota\n\n#### 2026-01-08 | email (inbound) | hi\n"
    assert _op.parse_networking_interactions(net).latest("Ann Lo", "Iota") == date(2026, 1, 8)


def test_a_noted_resolved_status_lands_in_its_bucket(tmp_path):
    write_fixture(tmp_path, "data/outreach-log.md", """\
        # Outreach Log

        | Date | Type | Channel | Name | Company | Subject | Status |
        |------|------|---------|------|---------|---------|--------|
        | 2026-02-10 | cold-outreach | email | Jane Doe | Acme | Hello | Replied, call set |
        | 2026-02-10 | cold-outreach | email | Sam Roe | Beta | Hello | No reply, closed |
        | 2026-02-10 | cold-outreach | email | Kim Poe | Gamma | Hello | Closed, thanks |
    """)
    result = run_script("outreach_pending.py", "--target-date", "2026-02-26",
                        "--repo-root", str(tmp_path))
    r = result["recent_outreach"]
    assert (r["replied"], r["sent"]) == (1, 3)
    assert result["awaiting_response"] == []
    assert [e["name"] for e in result["awaiting_response_overdue"]] == ["Sam Roe"]
    assert r["no_reply"] == 1 and r["closed"] == 1 and r["sanity_warnings"] == []
