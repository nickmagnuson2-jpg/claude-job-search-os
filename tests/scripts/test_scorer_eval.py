"""Tests for tools/scorer_eval.py — the read-only calibration outcome resolver.

Covers the 4-class weak-label taxonomy (engaged=positive / rejected-early=negative /
self-declined=excluded / unlabeled) and the cross-tool parity guard that pins the
local pipeline row-split to pipe_read's active-row count (fable-audit Theme 2 lesson).
"""
import json
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tools"))

from tools import scorer_eval as se


# --- company outcome taxonomy ----------------------------------------------

def test_engaged_stage_is_positive():
    assert se.classify_company_outcome("Phone Screen") == se.POSITIVE
    assert se.classify_company_outcome("Interview - onsite loop") == se.POSITIVE
    assert se.classify_company_outcome("Offer") == se.POSITIVE


def test_engagement_recovered_from_notes_when_stage_is_terminal():
    # A company that interviewed then got rejected: Stage lost it, Notes kept it.
    assert se.classify_company_outcome(
        "Closed - rejected", "Recruiter screen passed 3/10; onsite 3/20") == se.POSITIVE


def test_notes_product_description_is_not_engagement():
    # Bare description words must NOT count as a process event.
    assert se.classify_company_outcome(
        "Considered - passed (self)", "Inventory forecasting SaaS; we offer a use case tool") == se.SELF_DECLINED


def test_nick_self_pass_is_excluded_not_negative():
    assert se.classify_company_outcome("Considered - passed (self, 3/2)") == se.SELF_DECLINED
    assert se.classify_company_outcome("Withdrawn", "Applied via Ashby; GTM role") == se.SELF_DECLINED


def test_terminal_without_engagement_is_negative():
    assert se.classify_company_outcome("Closed - they passed") == se.NEGATIVE
    assert se.classify_company_outcome("Closed - not a fit") == se.NEGATIVE


def test_backlog_and_pending_are_unlabeled():
    assert se.classify_company_outcome("Researching") == se.UNLABELED
    assert se.classify_company_outcome("To Evaluate") == se.UNLABELED
    assert se.classify_company_outcome("Applied 2026-03-04 via a job board") == se.UNLABELED


def test_engaged_then_nick_withdrew_stays_positive():
    # Priority: mutual engagement wins over a later self-withdrawal.
    assert se.classify_company_outcome("Withdrawn", "Executive screen scheduled 3/12") == se.POSITIVE


# --- contact outcome taxonomy ----------------------------------------------

def test_contact_reply_is_positive():
    assert se.classify_contact_outcome("Replied") == se.POSITIVE


def test_contact_sent_or_noreply_is_negative():
    assert se.classify_contact_outcome("Sent") == se.NEGATIVE
    assert se.classify_contact_outcome("No reply") == se.NEGATIVE


def test_contact_drafted_is_unlabeled():
    assert se.classify_contact_outcome("Drafted") == se.UNLABELED
    assert se.classify_contact_outcome("Scheduled") == se.UNLABELED


def test_every_other_send_status_is_negative_and_a_networking_reply_positive():
    """Q281 a (2026-12-17): acted on = a send under tools/outreach_sends.py."""
    for status in ("Delivered", "Bounced", "Closed", "Delivery unknown"):
        assert se.classify_contact_outcome(status) == se.NEGATIVE
    assert se.classify_contact_outcome("Sent", replied=True) == se.POSITIVE
    # A row never sent cannot have been answered, whatever networking.md holds.
    assert se.classify_contact_outcome("Drafted", replied=True) == se.UNLABELED


# --- tally excludes self-declined + unlabeled from resolved -----------------

def test_resolved_excludes_declined_and_unlabeled():
    rows = [
        {"label": se.POSITIVE}, {"label": se.POSITIVE},
        {"label": se.NEGATIVE},
        {"label": se.SELF_DECLINED}, {"label": se.SELF_DECLINED},
        {"label": se.UNLABELED},
    ]
    t = se._tally(rows)
    assert t["resolved"] == 3           # 2 pos + 1 neg
    assert t["total"] == 6
    assert t["self-declined"] == 2


# --- cross-tool parity: local row-split vs pipe_read active count -----------

def test_verified_ledger_overrides_deterministic(tmp_path):
    """A verified ledger label wins over the deterministic stage classification."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "job-pipeline.md").write_text(
        "| Company | Role | Stage | Date | Next | CV | Notes | URL |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| Acme | PM | Closed - rejected | 1/1 | - | - | applied then closed | u |\n",
        encoding="utf-8",
    )
    caldir = tmp_path / "data" / "calibration"
    caldir.mkdir()
    # Deterministic on 'Closed - rejected' (no engagement) = negative; ledger says engaged.
    (caldir / "company-outcomes.json").write_text(
        json.dumps([{"entity": "Acme", "final_label": "engaged"}]), encoding="utf-8",
    )
    import importlib
    import tools.scorer_eval as se_mod
    importlib.reload(se_mod)
    rows = se_mod.resolve_company_outcomes(tmp_path)
    acme = [r for r in rows if r["entity"] == "Acme"][0]
    assert acme["label"] == se_mod.POSITIVE          # engaged -> positive (ledger wins)
    assert acme["deterministic_label"] == se_mod.NEGATIVE
    assert acme["source"] == "verified"


def test_no_ledger_falls_back_to_deterministic(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "job-pipeline.md").write_text(
        "| Company | Role | Stage | Date | Next | CV | Notes | URL |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| Beta | PM | Phone Screen | 1/1 | - | - | - | u |\n",
        encoding="utf-8",
    )
    rows = se.resolve_company_outcomes(tmp_path)
    beta = [r for r in rows if r["entity"] == "Beta"][0]
    assert beta["source"] == "deterministic"
    assert beta["label"] == se.POSITIVE


def test_ledger_label_map_covers_taxonomy():
    assert set(se.LEDGER_LABEL_MAP) == {"engaged", "rejected-early", "self-declined", "unlabeled"}
    assert se.LEDGER_LABEL_MAP["engaged"] == se.POSITIVE
    assert se.LEDGER_LABEL_MAP["rejected-early"] == se.NEGATIVE


def test_pipeline_row_split_parity_with_pipe_read():
    """The local all-rows split, restricted to non-terminal rows, must match
    pipe_read's active_entries count on the live pipeline — so the two parsers
    can't silently diverge (Theme 2 lesson)."""
    from tools import pipe_read, stage_vocab
    path = REPO_ROOT / "data" / "job-pipeline.md"
    if not path.exists():
        import pytest
        pytest.skip("live pipeline not present in this env")
    content = path.read_text(encoding="utf-8")
    pr = pipe_read.parse_pipeline(content, date.today())
    pr_active = len(pr["active_entries"])
    my_nonterminal = sum(
        1 for _c, s, _n in se._pipeline_rows(content) if not stage_vocab.is_terminal_stage(s)
    )
    assert my_nonterminal == pr_active, (my_nonterminal, pr_active)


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


def test_pipeline_rows_yield_company_stage_and_notes_for_every_row():
    content = _pipe_doc("| Acme | PM | Applied | 2026-02-01 | x | — | had a screen | — |", *_SKIPPED_ROWS,
                        "| Gone | PM | Closed - rejected | 2026-02-01 | — | — | — | — |",
                        "| Bare | PM | To Evaluate |")
    assert list(se._pipeline_rows(content)) == [
        ("Acme", "Applied", "had a screen"), ("Gone", "Closed - rejected", "—"), ("Bare", "To Evaluate", "")]


def test_pipeline_rows_ignore_indented_rows():
    """BEHAVIOR CHANGE 2026-10-24 (moved onto pipe_read): an indented row is not a
    pipeline row for /pipe, so the scorer no longer labels it."""
    content = _pipe_doc("| Acme | PM | Applied | 2026-02-01 | x | — | — | — |",
                        " | Indented | PM | Applied | 2026-02-01 | x | — | — | — |")
    assert [c for c, _s, _n in se._pipeline_rows(content)] == ["Acme"]


def test_resolve_contact_outcomes_reads_every_seven_cell_row_with_a_recipient(tmp_path):
    """Pinned 2026-10-24 before the outreach-log readers share one parser."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "|---|---|---|---|---|---|---|\n"
        "| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Replied |\n"
        "| 2026-02-02 | cold | email |  | Acme | Hi | Sent |\n"
        "| 2026-02-03 | Sent |\n"
        "| 2026-02-04 | cold | email | Bo Sample | Beta | Hi | Sent |\n", encoding="utf-8")
    out = se.resolve_contact_outcomes(tmp_path)
    assert [(r["entity"], r["company"], r["status"]) for r in out] == [
        ("Ann Example", "Acme", "Replied"), ("Bo Sample", "Beta", "Sent")]
    assert [r["label"] for r in out] == [se.classify_contact_outcome("Replied"),
                                         se.classify_contact_outcome("Sent")]
    assert se.resolve_contact_outcomes(tmp_path / "missing") == []


def test_networking_only_sends_are_contact_outcomes(tmp_path):
    """3194.F1 / Q281 a: a send logged only in networking.md (a thread reply, a text) is a
    send under tools/outreach_sends.py, so it is a labeled contact outcome. A call is not
    (Q303 a). A networking entry a row already stands for is not counted twice."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "|---|---|---|---|---|---|---|\n"
        "| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Sent |\n"
        "| 2026-02-02 | cold | email | Dee Draft | Delta | Hi | Drafted |\n", encoding="utf-8")
    (tmp_path / "data" / "networking.md").write_text(
        "### Ann Example — Acme\n\n#### 2026-02-01 | email (outbound) | Hi\n\n"
        "### Cy Sample — Gamma\n\n#### 2026-02-03 | text (outbound) | texted\n\n"
        "#### 2026-02-04 | call (outbound) | called\n", encoding="utf-8")
    out = se.resolve_contact_outcomes(tmp_path)
    assert sorted((r["entity"], r["label"]) for r in out) == [
        ("Ann Example", se.NEGATIVE), ("Cy Sample", se.NEGATIVE),
        ("Dee Draft", se.UNLABELED)]


def _log(tmp_path, log, net):
    (tmp_path / "data").mkdir(exist_ok=True)
    if log is not None:
        (tmp_path / "data" / "outreach-log.md").write_text(log, encoding="utf-8")
    (tmp_path / "data" / "networking.md").write_text(net, encoding="utf-8")
    return se.resolve_contact_outcomes(tmp_path)


_HDR = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "|---|---|---|---|---|---|---|\n")


def test_a_row_with_a_note_in_its_status_is_positive_after_a_later_reply(tmp_path):
    """5.F1 (Q306 a): "Sent 11:39 AM + resume attached" is a send; the later inbound upgrades it."""
    out = _log(tmp_path, _HDR + "| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Sent 11:39 AM + resume attached |\n",
               "### Ann Example — Acme\n\n#### 2026-02-05 | email (inbound) | yes\n")
    assert [(r["entity"], r["label"]) for r in out] == [("Ann Example", se.POSITIVE)]


def test_a_two_way_networking_entry_is_a_reply_and_so_positive(tmp_path):
    """6.F1 (Q306 a): one entry records the send and the reply; it is POSITIVE with no later entry."""
    out = _log(tmp_path, _HDR, "### Lee Sample — Beta\n\n#### 2026-02-05 | text (two-way) | thread\n")
    assert [(r["entity"], r["status"], r["label"]) for r in out] == [
        ("Lee Sample", "Replied", se.POSITIVE)]


def test_a_reply_under_an_archived_section_reaches_its_send(tmp_path):
    """6.F2: the archived heading must not change the key a reply is looked up by."""
    out = _log(tmp_path, _HDR,
               "### [ARCHIVED] Ann Lo — Iota\n\n#### 2026-02-05 | email (outbound) | hi\n\n"
               "#### 2026-02-09 | email (inbound) | yes\n")
    assert [(r["entity"], r["label"]) for r in out] == [("Ann Lo", se.POSITIVE)]


def test_a_row_alone_is_positive_when_networking_holds_a_later_reply(tmp_path):
    """6.F3: no networking send stands beside the row, so only the row-path cross-read can
    make it POSITIVE (the Sam fixture in test_outreach_send_consistency had a text send too)."""
    out = _log(tmp_path, _HDR + "| 2026-02-01 | cold | email | Ann Example | Acme | Hi | Sent |\n",
               "### Ann Example — Acme\n\n#### 2026-02-05 | email (inbound) | yes\n")
    assert [(r["entity"], r["label"]) for r in out] == [("Ann Example", se.POSITIVE)]


def test_networking_sends_are_read_when_the_outreach_log_is_missing(tmp_path):
    """6.F4: a networking log with no outreach log still holds sends under the one rule."""
    out = _log(tmp_path, None, "### Cy Sample — Gamma\n\n#### 2026-02-03 | text (outbound) | hi\n")
    assert [(r["entity"], r["label"]) for r in out] == [("Cy Sample", se.NEGATIVE)]


def test_resolve_contact_outcomes_ignores_indented_rows(tmp_path):
    """BEHAVIOR CHANGE 2026-10-24 (now read through outreach_read): an indented row
    used to be read because the line was stripped first."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n|---|---|---|---|---|---|---|\n"
        " | 2026-02-01 | cold | email | Ann Example | Acme | Hi | Replied |\n", encoding="utf-8")
    assert se.resolve_contact_outcomes(tmp_path) == []


# --- the old owner-named spelling still reads, built from the profile (S1 2026-11-29) -----

def test_a_legacy_owner_named_label_reads_as_self_declined(tmp_path):
    (tmp_path / "data/calibration").mkdir(parents=True)
    (tmp_path / "data/profile.md").write_text("# Profile\n\n- **Name:** Robin Quillfeather\n")
    (tmp_path / "data/calibration/company-outcomes.json").write_text(json.dumps(
        [{"entity": "Acme", "final_label": "robin-declined"},
         {"entity": "Beta", "final_label": "casey-declined"}]))
    led = se.load_verified_ledger(tmp_path)
    assert se.scorer_label(led["Acme"]) == se.SELF_DECLINED
    assert se.scorer_label(led["Beta"]) is None        # not the owner's name: unrecognised
    assert se.declined_spellings(tmp_path) == {"self-declined", "robin-declined"}
    assert se.declined_spellings(tmp_path / "nowhere") == {"self-declined"}



# --- mutation survivors (S1 7161c0a6): the report's table header and rows -------------------

def test_the_report_table_names_self_declined_and_shows_each_domain_row():
    t = {"positive": 1, "negative": 2, "self-declined": 3, "unlabeled": 4, "resolved": 3,
         "total": 10, "metric_ready": False}
    md = se.render_report({"which-company": t})
    assert "| Domain | Positive | Negative | self-declined | Unlabeled |" in md
    assert "| which-company | 1 | 2 | 3 | 4 |" in md
