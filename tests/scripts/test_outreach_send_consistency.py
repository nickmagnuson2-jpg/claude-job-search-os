"""One rule for "outreach sent", read by every outreach metric (owner ruling Q281 a, 2026-12-17).

The bug class: the same fact, "a message went out", had three definitions. Five metrics
counted outreach-log rows only, so a reply inside a thread or a text logged through
/networking was not outreach; day_check and todo_daily_metrics also counted networking.md,
each with its own matching; scorer_eval treated only Sent and No reply as acted on. On the
live files the definitions disagreed.

These tests enforce:
  1. SINGLE SOURCE OF TRUTH - every consumer imports tools/outreach_sends.py, and no tool
     other than it defines a send-status set or a send-matching rule.
  2. CROSS-TOOL PARITY - on one fixture every consumer reports the same sends.
  3. THE RULE - what counts and what does not, on the cases the ruling named.

Names, companies and subjects are placeholders.
"""
import ast
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402

# Every tool that counts, lists or labels outreach sends, and the import it must carry.
CONSUMERS = {
    "conversations_metric.py": "from outreach_sends import",
    "outreach_metrics.py": "from outreach_sends import",
    "outreach_pending.py": "from outreach_sends import",
    "outreach_reply_split.py": "from outreach_sends import",
    "outreach_monthly_series.py": "from outreach_sends import",
    "day_check.py": "from outreach_sends import",
    "todo_daily_metrics.py": "from outreach_sends import",
    "scorer_eval.py": "from outreach_sends import",
    "outreach_status.py": "from outreach_sends import",
}

# The local copies that were the drifting definitions. None may reappear outside
# outreach_sends.py.
_BANNED_LOCAL_DEFS = [
    re.compile(r"^\s*SENT_STATES\s*=", re.M),
    re.compile(r"^\s*SENT_STATUSES\s*=", re.M),
    re.compile(r"^\s*def\s+same_person\b", re.M),
    re.compile(r"^\s*def\s+parse_outreach_today\b", re.M),
    re.compile(r"^\s*def\s+parse_networking_touches_today\b", re.M),
    re.compile(r"""startswith\(\s*["']drafted["']\s*\)""", re.I),
]


def _string_collections(src: str):
    """Every set, list or tuple literal of strings in a module, lower-cased."""
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
            vals = {e.value.strip().lower() for e in node.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)}
            if vals:
                yield vals


@pytest.mark.parametrize("fname", sorted(CONSUMERS))
def test_consumer_imports_the_one_send_rule(fname):
    src = (TOOLS_DIR / fname).read_text(encoding="utf-8")
    assert CONSUMERS[fname] in src, f"{fname} must read sends through tools/outreach_sends.py"


@pytest.mark.parametrize("path", sorted(p for p in TOOLS_DIR.glob("*.py")
                                        if p.name != "outreach_sends.py"),
                         ids=lambda p: p.name)
def test_no_tool_keeps_its_own_send_rule(path):
    src = path.read_text(encoding="utf-8")
    offenders = [p.pattern for p in _BANNED_LOCAL_DEFS if p.search(src)]
    # A collection naming "sent" and "no reply" but not "drafted" is a send-status set,
    # whatever it is called. The full status vocabulary (with Drafted) is not.
    offenders += [sorted(v) for v in _string_collections(src)
                  if {"sent", "no reply"} <= v and "drafted" not in v]
    assert not offenders, (f"{path.name} keeps a local send rule {offenders}; "
                           f"read tools/outreach_sends.py instead")


def test_outreach_status_shares_the_send_statuses():
    import outreach_status
    assert outreach_status.SENT_STATUSES is osd.SENT_STATUSES


def test_conversations_metric_and_day_check_share_the_send_states():
    import conversations_metric
    import day_check
    assert conversations_metric.SENT_STATES is osd.SENT_STATES
    assert not hasattr(day_check, "SENT_STATES") or day_check.SENT_STATES is osd.SENT_STATES


# ---------------------------------------------------------------------------
# The fixture: three send rows, a Drafted row, an unknown status, and networking entries
# that are absorbed by a row, stand alone, or are not sends at all.
# ---------------------------------------------------------------------------

D = date(2026, 1, 7)  # a Wednesday; the week starts 2026-01-05

OUTREACH = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-01-05 | cold-outreach | email | Sam Example | Acme Corp | Intro | Sent | none |
| 2026-01-06 | follow-up | email | Lee Sample | Beta Inc | Re: hi | Replied | none |
| 2026-01-06 | draft-email | email | Robin Test | Gamma | Note | Drafted | none |
| 2026-01-07 | cold-outreach | email | Kim Demo + Pat Demo | Delta | Hello | Bounced | none |
| 2026-01-07 | follow-up | linkedin | Max Probe | Epsilon | Ping | Scheduled | none |
"""

NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Sam Example | Acme Corp | PM | peer | 2026-01-01 | — | — |

## Interaction Log

### Sam Example — Acme Corp

#### 2026-01-05 | email (outbound) | Intro

#### 2026-01-05 | text (outbound) | texted a link too

#### 2026-01-08 | email (inbound) | answered

### Lee Sample — Beta Inc

#### 2026-01-06 | email (outbound) | Re: hi

#### 2026-01-07 | email (two-way) | thread reply and their answer

### Robin Test — Gamma

#### 2026-01-06 | email | Note

### Kim Demo — Delta

#### 2026-01-07 | email (outbound) | Hello

### Pat Demo — Delta

#### 2026-01-07 | email (outbound) | Hello

### Max Probe — Epsilon

#### 2026-01-07 | linkedin (outbound) | Ping
"""

# (date, person) for every send the rule finds in the fixture.
EXPECTED = [
    ("2026-01-05", "Sam Example"),        # row, absorbs the same-day email entry
    ("2026-01-06", "Lee Sample"),         # row (Replied is a send)
    ("2026-01-07", "Kim Demo + Pat Demo"),  # one row, two people, Bounced is a send
    ("2026-01-05", "Sam Example"),        # the text the same day is its own send
    ("2026-01-07", "Lee Sample"),         # a thread reply logged only in networking.md
    ("2026-01-07", "Max Probe"),          # its row is not a send (Scheduled), the entry is
]


def test_the_rule_on_the_fixture():
    got = [(s["date"], s["recipient"]) for s in osd.sends(OUTREACH, NETWORKING)]
    assert got == EXPECTED
    assert [s["source"] for s in osd.sends(OUTREACH, NETWORKING)] == (
        ["outreach-log"] * 3 + ["networking.md"] * 3)


def test_a_plain_entry_and_a_drafted_row_are_not_sends():
    names = {s["recipient"] for s in osd.sends(OUTREACH, NETWORKING)}
    assert "Robin Test" not in names


def test_an_inbound_entry_is_not_a_send():
    net = "## Interaction Log\n### Ann Lo\n#### 2026-01-07 | email (inbound) | hi\n"
    assert osd.sends("", net) == []


@pytest.mark.parametrize("kind", ["call (two-way)", "call (outbound)", "video (two-way)",
                                  "coffee (two-way)", "in-person (two-way)", "Zoom (outbound)"])
def test_a_live_conversation_is_not_outreach_sent(kind):
    """Owner ruling Q303 a: only messages count; calls, video and coffee do not."""
    net = f"## Interaction Log\n### Ann Lo\n#### 2026-01-07 | {kind} | talked\n"
    assert osd.sends("", net) == []
    assert not osd.entry_is_send(kind)


@pytest.mark.parametrize("kind", ["email (outbound)", "linkedin (two-way)", "LinkedIn (outbound)",
                                  "text (outbound)", "imessage (two-way)"])
def test_a_message_is_outreach_sent(kind):
    net = f"## Interaction Log\n### Ann Lo\n#### 2026-01-07 | {kind} | hi\n"
    assert len(osd.sends("", net)) == 1


def test_a_row_absorbs_one_entry_per_person_preferring_its_channel():
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
           "| 2026-01-07 | follow-up | email | Ann Lo | Iota | Re | Sent |\n")
    net = ("## Interaction Log\n### Ann Lo — Iota\n"
           "#### 2026-01-07 | text (outbound) | a text\n"
           "#### 2026-01-07 | email (outbound) | Re\n")
    left = [s for s in osd.sends(out, net) if s["source"] == "networking.md"]
    assert [s["channel"] for s in left] == ["text"]


def test_a_row_takes_any_channel_when_none_matches():
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
           "| 2026-01-07 | follow-up | email | Ann Lo | Iota | Re | Sent |\n")
    net = "## Interaction Log\n### Ann Lo — Iota\n#### 2026-01-07 | text (outbound) | a text\n"
    assert [s["source"] for s in osd.sends(out, net)] == ["outreach-log"]


ROW_0107 = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
            "| 2026-01-07 | follow-up | email | Ann Lo | Iota | Re | Sent |\n")


def test_a_row_dated_a_day_off_its_entry_still_stands_for_it():
    """Rows typed with a date other than their entry's: one send, not two."""
    for d in ("2026-01-06", "2026-01-08"):
        net = f"## Interaction Log\n### Ann Lo — Iota\n#### {d} | email (outbound) | Re\n"
        assert [s["source"] for s in osd.sends(ROW_0107, net)] == ["outreach-log"], d


def test_an_entry_two_days_off_is_its_own_send():
    net = "## Interaction Log\n### Ann Lo — Iota\n#### 2026-01-09 | email (outbound) | Re\n"
    assert len(osd.sends(ROW_0107, net)) == 2


def test_the_same_day_entry_is_taken_before_an_adjacent_one():
    """A reply in the thread the next day stays a send of its own."""
    net = ("## Interaction Log\n### Ann Lo — Iota\n"
           "#### 2026-01-07 | email (outbound) | Re\n"
           "#### 2026-01-08 | email (outbound) | thread reply\n")
    left = [s["subject"] for s in osd.sends(ROW_0107, net) if s["source"] == "networking.md"]
    assert left == ["thread reply"]


def test_a_row_with_an_undated_cell_absorbs_nothing():
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
           "| TBD | follow-up | email | Ann Lo | Iota | Re | Sent |\n")
    net = "## Interaction Log\n### Ann Lo — Iota\n#### 2026-01-07 | email (outbound) | Re\n"
    assert len(osd.sends(out, net)) == 2


def test_first_name_rows_match_full_name_sections_and_archived_ones():
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
           "| 2026-01-07 | follow-up | email | Ann | Iota | Re | Sent |\n")
    net = "## Interaction Log\n### [ARCHIVED] Ann Lo — Iota\n#### 2026-01-07 | email (outbound) | Re\n"
    assert len(osd.sends(out, net)) == 1


def test_a_different_person_is_not_absorbed():
    out = ("| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
           "| 2026-01-07 | follow-up | email | Ann Lo | Iota | Re | Sent |\n")
    net = "## Interaction Log\n### Ann Ma — Iota\n#### 2026-01-07 | email (outbound) | Re\n"
    assert len(osd.sends(out, net)) == 2


def test_an_entry_outside_a_contact_section_is_nobodys():
    net = "## Interaction Log\n#### 2026-01-07 | email (outbound) | stray\n"
    assert osd.sends("", net) == []
    net = "### Ann Lo\n## Notes\n#### 2026-01-07 | email (outbound) | after a ## heading\n"
    assert osd.sends("", net) == []
    net = "### Ann Lo\n### ---\n#### 2026-01-07 | email (outbound) | under a separator\n"
    assert osd.sends("", net) == []


def test_networking_sends_carry_company_channel_and_status():
    s = osd.networking_sends("### Ann Lo — Iota\n#### 2026-01-07 | text (outbound) | hi\n")
    assert s == [{"date": "2026-01-07", "recipient": "Ann Lo", "company": "Iota",
                  "channel": "text", "subject": "hi", "skill": "networking",
                  "status": "Sent", "source": "networking.md"}]
    # 6.F1: a two-way entry is the send and the reply in one, so its status is Replied.
    two = osd.networking_sends("### Ann Lo — Iota\n#### 2026-01-07 | text (two-way) | hi\n")
    assert [r["status"] for r in two] == ["Replied"]


@pytest.mark.parametrize("status,want", [
    ("Sent", True), ("replied", True), ("Delivered", True), ("Bounced", True),
    ("No reply", True), ("Delivery unknown", True), ("Closed", True), (" Sent ", True),
    ("Sent 11:39 AM + resume attached", True), ("Bounced then resent", True),
    ("No reply, closed", True), ("Sentinel", False), ("Replying", False),
    ("Drafted", False), ("Scheduled", False), ("Not sent", False), ("", False)])
def test_row_is_send(status, want):
    assert osd.row_is_send({"status": status}) is want


@pytest.mark.parametrize("a,b,want", [
    ("Ann", "Ann Lo", True), ("Ann Lo", "ann lo", True), ("Ann Lo", "Ann", True),
    ("Ann Lo", "Ann Ma", False), ("", "Ann", False), ("Lo", "Ann Lo", False)])
def test_same_person(a, b, want):
    assert osd.same_person(a, b) is want


def test_recipients_split_and_drop_the_introducer():
    assert osd.recipients("Ann Lo + Bo Ma (via Cy)") == ["Ann Lo", "Bo Ma"]
    assert osd.recipients("Ann Lo & Bo Ma, Cy Ng") == ["Ann Lo", "Bo Ma", "Cy Ng"]


# ---------------------------------------------------------------------------
# 2. Cross-tool parity: every consumer reports the fixture's six sends.
# ---------------------------------------------------------------------------

@pytest.fixture
def root(tmp_path):
    write_fixture(tmp_path, "data/outreach-log.md", OUTREACH)
    write_fixture(tmp_path, "data/networking.md", NETWORKING)
    write_fixture(tmp_path, "data/job-pipeline.md",
                  "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
                  "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
    (tmp_path / "coaching" / "progress").mkdir(parents=True)
    return tmp_path


def test_parity_conversations_metric(root):
    import conversations_metric as cm
    out = cm.count_outreach(root / "data/outreach-log.md", D, root / "data/networking.md")
    assert out["counts"]["30d"] == len(EXPECTED)


def test_parity_conversations_metric_needs_both_logs(root):
    import conversations_metric as cm
    out = cm.count_outreach(root / "data/outreach-log.md", D, root / "data/missing.md")
    assert out["readable"] is False and out["counts"] is None


def test_parity_outreach_metrics(root):
    import outreach_metrics as om
    res = om.compute(OUTREACH, NETWORKING, [], D)
    assert res["totals"]["touches"] == len(EXPECTED)
    assert {f["skill"]: f["n"] for f in res["by_skill"]}["networking"] == 3


def test_parity_outreach_pending(root):
    import outreach_pending as op
    res = op.parse_outreach_log(OUTREACH, D, 30, 5,
                                networking_interactions=op.parse_networking_interactions(NETWORKING),
                                networking_content=NETWORKING)
    assert res["recent_outreach"]["sent"] == len(EXPECTED)


def test_outreach_pending_lists_only_outreach_log_rows_as_awaiting(root):
    """A networking-only send is counted, not listed: whether it belongs in /standup's
    awaiting lists is an open question for the owner (build report)."""
    import outreach_pending as op
    res = op.parse_outreach_log(OUTREACH, date(2026, 1, 20), 30, 5,
                                networking_interactions=op.parse_networking_interactions(NETWORKING),
                                networking_content=NETWORKING)
    listed = {e["name"] for e in res["awaiting_response_overdue"] + res["awaiting_response"]}
    assert "Max Probe" not in listed


def test_parity_day_check(root):
    import day_check as dcheck
    out = dcheck.collect(root, D)
    # day_check counts people per day: 01-05 Sam (the email and the text are one person),
    # 01-06 Lee, 01-07 Kim, Pat (one row, two people), Lee and Max.
    assert out["counts"]["sends"]["week"] == 6
    assert out["counts"]["sends"]["today"] == 4


def test_parity_todo_daily_metrics(root, capsys):
    import todo_daily_metrics as tdm
    todos = ("# To-Dos\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n\n"
             "## Completed\n\n| Task | Priority | Completed | Notes |\n|---|---|---|---|\n")
    (root / "output").mkdir()
    tdm._run(todos, "", "## Active\n", NETWORKING, OUTREACH, "", root / "output", root, D)
    out = json.loads(capsys.readouterr().out)
    today = [(o["date"], o["name"]) for o in out["outreach_sent_today"]]
    assert today == [(d, p) for d, p in EXPECTED if d == D.isoformat()]
    assert [o["source"] for o in out["outreach_sent_today"]] == [
        "outreach-log", "networking.md", "networking.md"]
    assert [o["name"] for o in out["outreach_touches_today_from_networking"]] == [
        "Lee Sample", "Max Probe"]


def _script(root, name, *args):
    r = subprocess.run([sys.executable, str(TOOLS_DIR / name), "--repo-root", str(root), *args],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_parity_outreach_reply_split(root):
    out = _script(root, "outreach_reply_split.py", "--mature-before", "2026-01-07")
    assert f"sends {len(EXPECTED)} email sends 4" in out


def test_parity_outreach_monthly_series(root):
    out = _script(root, "outreach_monthly_series.py", "--end", "2026-01-31")
    assert re.search(rf"^2026-01 \| {len(EXPECTED)} \|", out, re.M), out


def test_parity_scorer_eval_labels_every_send_and_nothing_else(root):
    """3194.F1: the labeled contact outcomes are the sends of the one rule, rows first, then
    the networking-only sends (Q281 a); a Drafted or unknown-status row is unlabeled."""
    import scorer_eval
    rows = scorer_eval.resolve_contact_outcomes(root)
    labeled = [r for r in rows if r["label"] != scorer_eval.UNLABELED]
    assert [r["entity"] for r in labeled] == [s["recipient"] for s in osd.sends(OUTREACH, NETWORKING)]


def test_scorer_eval_reads_a_networking_reply_as_positive(root):
    """Sam's row says Sent; networking.md holds the reply (Q281 a). Sam's text and Lee's
    two-way entry stand on no row, so each is its own labeled outcome."""
    import scorer_eval
    rows = [(r["entity"], r["status"], r["label"])
            for r in scorer_eval.resolve_contact_outcomes(root)]
    assert ("Sam Example", "Sent", scorer_eval.POSITIVE) in rows
    assert ("Lee Sample", "Replied", scorer_eval.POSITIVE) in rows
    assert ("Kim Demo + Pat Demo", "Bounced", scorer_eval.NEGATIVE) in rows
    assert ("Robin Test", "Drafted", scorer_eval.UNLABELED) in rows
    nets = [(e, l) for e, st, l in rows if st == "Sent" and (e, st, l) != ("Sam Example", st, l)]
    assert ("Lee Sample", scorer_eval.NEGATIVE) not in nets  # the 01-07 two-way entry is a reply (6.F1)
    assert ("Max Probe", scorer_eval.NEGATIVE) in nets   # a Scheduled row is no send; its entry is


def test_the_module_loads_by_path_from_anywhere(tmp_path):
    """It finds its sibling imports itself, so a loader that does not put tools/ on sys.path
    (runpy, an isolated interpreter in another directory) still gets the one rule."""
    code = ("import runpy, sys; m = runpy.run_path(sys.argv[1]); "
            "print(len(m['sends']('', '### Ann Lo\\n#### 2026-01-07 | text (outbound) | t\\n')))")
    r = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(TOOLS_DIR / "outreach_sends.py")],
                       capture_output=True, text=True, encoding="utf-8", cwd=str(tmp_path))
    assert (r.returncode, r.stdout.strip()) == (0, "1"), r.stderr


# ---- 7.F1 / 7.F3 / Codex 7.F2 (2026-12-18): one status classifier, one dedup rule -------------

@pytest.mark.parametrize("cell,want", [
    ("Sent", "Sent"), ("sent 11:39 AM + resume attached", "Sent"),
    ("Replied, call set", "Replied"), ("reply", "Replied"),
    ("No reply, closed", "No reply"), ("no_reply", "No reply"), ("Closed", "Closed"),
    ("Delivery unknown", "Delivery unknown"), ("Delivered 9 AM", "Delivered"),
    ("Bounced then resent", "Bounced"), ("Drafted", "Drafted"),
    ("Sentinel", None), ("Pending", None), ("", None)])
def test_canonical_status_is_the_one_status_classifier(cell, want):
    assert osd.canonical_status(cell) == want


def test_a_two_way_entry_absorbed_by_a_row_makes_the_row_replied():
    for d in ("2026-01-06", "2026-01-07", "2026-01-08"):
        net = f"## Interaction Log\n### Ann Lo — Iota\n#### {d} | email (two-way) | Hi\n"
        out = osd.sends(ROW_0107, net)
        assert [(s["source"], s["status"]) for s in out] == [("outreach-log", "Replied")], d


def test_a_noted_row_absorbing_a_two_way_entry_reads_replied():
    row = ROW_0107.replace("| Sent |", "| Sent 11:39 AM + resume attached |")
    net = "## Interaction Log\n### Ann Lo — Iota\n#### 2026-01-07 | email (two-way) | Hi\n"
    assert [s["status"] for s in osd.sends(row, net)] == ["Replied"]


def test_a_resolved_row_is_not_upgraded_by_an_absorbed_two_way_entry():
    row = ROW_0107.replace("| Sent |", "| No reply |")
    net = "## Interaction Log\n### Ann Lo — Iota\n#### 2026-01-07 | email (two-way) | Hi\n"
    assert [s["status"] for s in osd.sends(row, net)] == ["No reply"]


def test_a_same_named_contact_at_another_company_is_not_absorbed():
    net = "## Interaction Log\n### Ann Lo — Kappa\n#### 2026-01-07 | email (outbound) | Hi\n"
    assert [s["source"] for s in osd.sends(ROW_0107, net)] == ["outreach-log", "networking.md"]


def test_a_company_missing_on_either_side_matches_nothing():
    """Q314 b (3213.F1): a blank company is not a wildcard; the entry stands as its own send."""
    net = "## Interaction Log\n### Ann Lo\n#### 2026-01-07 | email (outbound) | Hi\n"
    assert [s["source"] for s in osd.sends(ROW_0107, net)] == ["outreach-log", "networking.md"]


_BANNED_STATUS_COPIES = [
    re.compile(r"""status[^\n]*\.(?:lower|casefold)\(\)\s*==\s*["'](?:replied|closed|no reply)["']"""),
    re.compile(r"""status[^\n]*\.(?:lower|casefold)\(\)\.startswith\(\s*["'](?:replied|bounced|sent)"""),
    re.compile(r"""status["']?\]?\s+(?:not\s+)?in\s+(?:SENT_STATUSES|OPEN_STATUSES)"""),
]


@pytest.mark.parametrize("path", sorted(TOOLS_DIR.glob("outreach_*.py"))
                         + [TOOLS_DIR / "scorer_eval.py"], ids=lambda p: p.name)
def test_no_tool_matches_a_status_cell_exactly(path):
    """7.F3: a status cell is read through outreach_sends.canonical_status, never compared raw."""
    if path.name == "outreach_sends.py":
        return
    src = path.read_text(encoding="utf-8")
    for rx in _BANNED_STATUS_COPIES:
        assert not rx.search(src), (path.name, rx.pattern)


def test_scorer_labels_a_noted_replied_row_positive():
    import scorer_eval
    assert scorer_eval.classify_contact_outcome("Replied, call set") == scorer_eval.POSITIVE


# Q314 b: the company and status rules of the consumers. A consumer may not define its own
# company matcher or contact key, split a raw status cell, or read a networking heading with
# a regex of its own (heading readers differed on the " - " separator, 3215.F8).
_CONSUMER_FILES = sorted(set(CONSUMERS) | {p.name for p in TOOLS_DIR.glob("outreach_*.py")}
                         - {"outreach_sends.py", "outreach_read.py", "outreach_write.py"})
_BANNED_CONSUMER_COPIES = [
    re.compile(r"^\s*def\s+(?:same_company|reconcile_key|contact_key|_company_key)\b", re.M),
    re.compile(r"status[^\n]*\.split\(\)\s*\[0\]"),
    re.compile(re.escape("^###\\s+(") + "|" + re.escape("^###\\s+(?:")),   # a contact-heading regex
    re.compile(r"\bfirst_company\b|comp_tok"),
]


@pytest.mark.parametrize("fname", _CONSUMER_FILES)
def test_consumers_keep_no_company_or_status_matcher(fname):
    src = (TOOLS_DIR / fname).read_text(encoding="utf-8")
    offenders = [p.pattern for p in _BANNED_CONSUMER_COPIES if p.search(src)]
    assert not offenders, f"{fname} matches companies or parses status itself: {offenders}"


def test_the_company_rule_is_the_repo_matcher():
    import company_key
    assert osd.same_company("Acme", "Acme Corp") and company_key.same_company("Acme", "Acme Corp")
    assert not osd.same_company("", "") and not osd.same_company("—", "—")
    import outreach_metrics, outreach_pending
    assert outreach_pending.reconcile_key is osd.contact_key
    assert outreach_metrics.norm_company("Acme Inc") == osd.company_id("Acme Inc")
