"""todo_daily_metrics.py parsers: exact outputs, written from the 2026-10-30 mutation run.

That run left 69 survivors in this file: rows that should be skipped (a header, a
separator, a short row, a non-table line) were never fed to the parsers, and results were
checked for presence rather than compared whole. Each test below pins one of those.
"""
import sys
from datetime import date

import pytest

from conftest import TOOLS_DIR

sys.path.insert(0, str(TOOLS_DIR))
import todo_daily_metrics as tdm  # noqa: E402

D = date(2026, 1, 7)
PIPE_HEAD = ("| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
             "| --- | --- | --- | --- | --- | --- | --- | --- |\n")


# --- parse_daily_log -------------------------------------------------------------------

def test_daily_log_counts_only_dated_entries():
    text = "# Daily Log\npreamble line\n### 2026-01-07\n**Completed today: 2**\n"
    out = tdm.parse_daily_log(text, D)
    assert out["entry_count"] == 1 and out["all_time"] == 2 and out["streak"] == 1


def test_daily_log_with_no_entries_has_zero_entries():
    assert tdm.parse_daily_log("# Daily Log\nnothing dated\n", D)["entry_count"] == 0


def _log_with_overdue(today_n, prior_n):
    days = [f"### 2026-01-{7 - i:02d}\nOverdue: {prior_n}\n" for i in range(1, 7)]
    return f"### 2026-01-07\nOverdue: {today_n}\n" + "".join(days) + f"### 2025-12-31\nOverdue: {prior_n}\n"


@pytest.mark.parametrize("today_n,prior_n,want", [
    (5, 0, "↑"), (0, 5, "↓"), (2, 2, "→"), (3, 2, "↑"), (1, 2, "↓"),
])
def test_overdue_trend_compares_today_with_the_prior_seven_days(today_n, prior_n, want):
    assert tdm.parse_daily_log(_log_with_overdue(today_n, prior_n), D)["overdue_trend"] == want


# --- outreach_sent_on (the one send rule, tools/outreach_sends.py, Q281 a) ------------

OUTREACH = ("| Date | Type | Channel | Recipient | Company | Subject | Status |\n"
            "|---|---|---|---|---|---|---|\n"
            "| 2026-01-07 | cold-outreach | email | Sam Example | Acme Corp | Hello | Sent |\n"
            "| 2026-01-07 | follow-up | linkedin | Lee Sample | Beta Inc | Ping | Drafted |\n"
            "| 2026-01-06 | cold-outreach | email | Old Row | Gamma | Hi | Sent |\n"
            "2026-01-07 | note | text | Not A Row | Delta | prose |\n")


def test_outreach_sent_on_returns_todays_send_rows_only():
    """A Drafted row was never sent (before 2026-12-17 every row dated today was listed)."""
    assert tdm.outreach_sent_on(OUTREACH, "", D) == [
        {"date": "2026-01-07", "type": "cold-outreach", "channel": "email",
         "name": "Sam Example", "company": "Acme Corp", "subject": "Hello",
         "source": "outreach-log"},
    ]


# --- find_research_today ---------------------------------------------------------------

def _dossier(root, slug, name, header_line_index, stamp="Last updated: 2026-01-07"):
    d = root / slug
    d.mkdir(parents=True, exist_ok=True)
    lines = ["filler\n"] * 20
    lines[header_line_index] = stamp + "\n"
    (d / f"{name}.md").write_text("".join(lines), encoding="utf-8")


def test_research_today_finds_only_dossiers_stamped_today_in_the_first_15_lines(tmp_path):
    out = tmp_path / "output"
    _dossier(out, "acme", "acme", 14)              # last line read: found
    _dossier(out, "beta", "beta", 15)              # 16th line: not read
    _dossier(out, "gamma", "notes", 0)             # not a dossier (stem != folder)
    _dossier(out, "delta", "delta", 2, "Last updated: 2026-01-06")
    assert tdm.find_research_today(out, D) == [{"name": "acme", "path": "output/acme/acme.md"}]


def test_research_today_on_an_empty_tree_is_an_empty_list(tmp_path):
    (tmp_path / "output").mkdir()
    assert tdm.find_research_today(tmp_path / "output", D) == []


# --- parse_changelog_today -------------------------------------------------------------

def test_changelog_today_lists_only_todays_headings():
    text = "## 2026-01-07 — First\n## 2026-01-06 — Old\n## 2026-01-07 - Second\n"
    assert tdm.parse_changelog_today(text, D) == [
        {"title": "First", "date": "2026-01-07"}, {"title": "Second", "date": "2026-01-07"}]
    assert tdm.parse_changelog_today("## 2026-01-06 — Old\n", D) == []


# --- _bucket_for_stage / parse_pipeline ------------------------------------------------

def test_terminal_stages_bucket_as_terminal():
    assert tdm._bucket_for_stage("Closed") == "terminal"
    assert tdm._bucket_for_stage(" rejected ") == "terminal"


@pytest.mark.parametrize("stage, bucket", [
    # Freeform closed stages: the exact-match set this tool used to keep missed all of these.
    ("Closed - they passed", "terminal"),
    ("Closed - rejected after final round", "terminal"),
    ("Considered - passed (my call)", "terminal"),
    ("Intro call done - declined, not a match", "terminal"),
    ("Rejected (email 1/5)", "terminal"), ("Withdrawn 2026-01-05", "terminal"),
    ("Skipped - wrong level", "terminal"), ("Accepted offer 1/5", "terminal"),
    # The six words the old set held, each still terminal.
    ("Closed", "terminal"), ("Rejected", "terminal"), ("Withdrawn", "terminal"),
    ("Skipped", "terminal"), ("Archived", "terminal"), ("Accepted", "terminal"),
    # stage_vocab reads "archived" as closed only when it is the whole cell.
    ("Archived 2026-01-05", "active_process"),
    # Live stages that contain or resemble a closing word.
    ("Accepted intro, screening next", "active_process"),
    ("Passed the screen", "active_process"),
    ("Deprioritized", "active_process"),
    ("Some new stage", "active_process"), ("", "active_process"),
    # The backlog, whatever its case and spacing.
    (" To Evaluate ", "evaluation_backlog"), ("TO APPLY", "evaluation_backlog"),
    ("Researching", "evaluation_backlog"),
])
def test_bucket_for_stage_by_spelling(stage, bucket):
    assert tdm._bucket_for_stage(stage) == bucket


def test_the_backlog_is_checked_before_the_terminal_rule(monkeypatch):
    """No stage is both today, so the order shows only if the terminal rule ever widens."""
    monkeypatch.setattr(tdm, "is_terminal_stage", lambda stage: True)
    assert tdm._bucket_for_stage("To Evaluate") == "evaluation_backlog"
    assert tdm._bucket_for_stage("Applied") == "terminal"


PIPE = ("# Pipeline\n\n## Active\n" + PIPE_HEAD +
        "| Acme | PM | Applied | 2026-01-01 | — | — | — | — |\n"
        "| Short | PM |\n"
        "| --- | x | Applied | 2026-01-01 | — | — | — | — |\n"
        "| — | x | Applied | 2026-01-01 | — | — | — | — |\n"
        "| Beta | Ops | To Evaluate | 2026-01-01 | — | — | — | — |\n"
        "| Gamma | CoS | Rejected | 2026-01-01 | — | — | — | — |\n"
        "\n## Archived\n" + PIPE_HEAD +
        "| Old Co | PM | Applied | 2025-01-01 | — | — | — | — |\n")


def test_parse_pipeline_buckets_only_real_active_rows():
    assert tdm.parse_pipeline(PIPE) == {
        "active_process": [{"company": "Acme", "role": "PM", "stage": "Applied"}],
        "evaluation_backlog": [{"company": "Beta", "role": "Ops", "stage": "To Evaluate"}],
        "terminal": [{"company": "Gamma", "role": "CoS", "stage": "Rejected"}],
    }


def test_parse_pipeline_without_an_active_heading_reads_the_whole_table():
    text = "# Pipeline\n" + PIPE_HEAD + "| Acme | PM | Applied | 2026-01-01 | — | — | — | — |\n"
    assert tdm.parse_pipeline(text)["active_process"] == [
        {"company": "Acme", "role": "PM", "stage": "Applied"}]


def test_is_separator_row_is_strictly_boolean():
    assert tdm._is_separator_row("---") is True and tdm._is_separator_row("Acme") is False


# --- _extract_dates --------------------------------------------------------------------

def test_extract_dates_skips_an_impossible_month_day_without_reusing_the_last_one():
    assert tdm._extract_dates("2/30", D) == []
    assert tdm._extract_dates("1/8 then 2/30", D) == [date(2026, 1, 8)]


# --- parse_upcoming_scheduled ----------------------------------------------------------

UP = ("# Pipeline\n\n## Active\n" + PIPE_HEAD +
      "| Acme | PM | Applied | 2026-01-01 | Interview Thu 1/8 2pm | — | — | — |\n"
      "| Short | PM | Applied | 2026-01-01 |\n"
      "| --- | x | Applied | 2026-01-01 | call 1/8 | — | — | — |\n"
      "Prose | with | pipes | here | call 1/8 | x |\n"
      "\n## Archived\n" + PIPE_HEAD +
      "| Old Co | PM | Applied | 2025-01-01 | Interview 1/8 | — | — | — |\n")


def test_upcoming_scheduled_reads_only_real_active_rows():
    out = tdm.parse_upcoming_scheduled(UP, D)
    assert [(e["company"], e["date"], e["is_event"]) for e in out] == [("Acme", "2026-01-08", True)]


def test_upcoming_scheduled_without_an_active_heading_reads_the_table():
    text = "# Pipeline\n" + PIPE_HEAD + "| Acme | PM | Applied | 2026-01-01 | call 1/8 | — | — | — |\n"
    assert [e["company"] for e in tdm.parse_upcoming_scheduled(text, D)] == ["Acme"]


def _scheduled(next_action, stage="Interviewing", today=D):
    text = ("# Pipeline\n\n## Active\n" + PIPE_HEAD
            + f"| Acme | PM | {stage} | 2026-01-01 | {next_action} | — | — | — |\n")
    return [(e["date"], e["is_event"]) for e in tdm.parse_upcoming_scheduled(text, today)]


@pytest.mark.parametrize("next_action,want", [
    # Prep, alone in its clause, in both orders and with each separator.
    ("Prep 1/8; interview 1/9", "2026-01-09"),
    ("Interview 1/9; prep 1/8", "2026-01-09"),
    ("Interview Fri 1/9, prep Thu 1/8", "2026-01-09"),
    ("Interview Fri 1/9 (prep 1/8)", "2026-01-09"),
    ("Interview Fri 1/9 2:00 PM. Prep 1/8", "2026-01-09"),
    ("Interview Fri 1/9 - prep Thu 1/8", "2026-01-09"),
    ("Prep 1/8 - interview with Casey 1/9", "2026-01-09"),
    ("Prep by Thu, 1/8, final panel with Casey and Robin on 1/9", "2026-01-09"),
    ("Prep 2026-01-08; interview 2026-01-09", "2026-01-09"),
    ("Prep 1/8 2:30 PM PT; interview 1/9 2pm", "2026-01-09"),
    ("Prep 1/8. Interview 1/9", "2026-01-09"),
    ("Interview 1/9; prep Thu. 1/8.", "2026-01-09"),
    # The other listed forms.
    ("Coffee 1/9 at noon; start /prep-interview by 1/8", "2026-01-09"),
    ("Review 1/8, run /debrief after the 1/9 screen", "2026-01-09"),
    ("Panel Fri 1/9 at 9 (moved from Thu 1/8 4:00 PM PT, per Casey 1/8)", "2026-01-09"),
    ("Panel Fri 1/9 (moved from Thu 1/8)", "2026-01-09"),
    ("Meeting rescheduled from 1/8. New day: 1/9", "2026-01-09"),
    ("Call moved from 1/8 2pm to 1/9", "2026-01-09"),
    ("Screen Fri 1/9. Dossier done 1/8 (output/acme/acme.md)", "2026-01-09"),
    ("First email to Casey Example sent 1/8 (in a thread); call 1/9", "2026-01-09"),
    ("Email sent 1/8 2pm to Casey; call 1/9", "2026-01-09"),
    ("Call 1/9. Brief sent 1/8 to Casey", "2026-01-09"),
    ("Application submitted 1/8; interview 1/9", "2026-01-09"),
    ("Nudge Robin if nothing by 1/8; interview 1/9", "2026-01-09"),
    # Prep that is a call, or that leads to one on the same date (review rounds 1 and 2).
    ("Prep call with Casey 1/8; update 1/9", "2026-01-08"),
    ("Call with Casey to prep 1/8; onsite 1/9", "2026-01-08"),
    ("Prep 1/8 interview; update 1/9", "2026-01-08"),
    ("Prep 1/8 interview 2pm; update 1/9", "2026-01-08"),
    ("Prep 1/8 2pm interview; update 1/9", "2026-01-08"),
    ("Prep 1/8 14:00 interview, update 1/9", "2026-01-08"),
    ("Prep 1/8, interview with Casey; update 1/9", "2026-01-08"),
    ("Prep 1/8, interview with Casey - update 1/9", "2026-01-08"),
    ("Prep 1/8, interview with Casey, update 1/9", "2026-01-08"),
    ("Prep 1/8, interview with Casey. Update 1/9", "2026-01-08"),
    ("Prep for the interview on Thu 1/8; notes 1/9", "2026-01-08"),
    ("Prep 1/8 and call Casey; onsite 1/9", "2026-01-08"),
    ("Interview prep 1/8; onsite 1/9", "2026-01-08"),
    # A near miss of each other form.
    ("Finish the case by 2026-01-08 2pm onsite; update 1/9", "2026-01-08"),
    ("Call Casey by 1/8; update 1/9", "2026-01-08"),
    ("Run /prep-interview before 1/8 call; update 1/9", "2026-01-08"),
    ("Review 1/8, interview 1/9", "2026-01-08"),
    ("Panel review 1/8, run /debrief 1/9", "2026-01-08"),
    ("Meeting moved from Casey 1/8; update 1/9", "2026-01-08"),
    ("Call moved from 1/9 to 1/8", "2026-01-08"),
    ("Call moved from 1/8 10am to 1/8 2pm; update 1/9", "2026-01-08"),
    ("Call (time per Casey 1/8); update 1/9", "2026-01-08"),
    ("Interview invite sent 1/8; update 1/9", "2026-01-08"),
    ("Onsite done 1/8; decision 1/9", "2026-01-08"),
    ("Case submitted 1/8 interview; update 1/9", "2026-01-08"),
    ("Interview if nothing by 1/8; update 1/9", "2026-01-08"),
    ("Start /prep-interview by 1/8 for the call; update 1/9", "2026-01-08"),
    ("Dossier done 1/8 before the call; update 1/9", "2026-01-08"),
    ("Application submitted 1/8 after the call; update 1/9", "2026-01-08"),
    ("Panel (moved from 1/7, per Casey 1/8 call); update 1/9", "2026-01-08"),
    # The call and its date stand apart, or words are joined by a slash.
    ("Interview - Thu 1/8; call Casey 1/9", "2026-01-08"),
    ("Interview with Casey, 1/8 2pm; call recap 1/9", "2026-01-08"),
    ("Thu 1/8 - interview with Casey; call Robin 1/9", "2026-01-08"),
    ("Interview (1/8); follow-up call 1/9", "2026-01-08"),
    ("Meet/greet 1/8; call 1/9", "2026-01-08"),
    # Two calls: the earliest.
    ("Call 1/8; onsite 1/9", "2026-01-08"),
    ("Onsite 1/9; call 1/8", "2026-01-08"),
    ("Interview with Casey 1/9, interview with Robin 1/8; prep 1/7", "2026-01-08"),
])
def test_only_a_listed_form_takes_a_date_from_the_call(next_action, want):
    """A prep date and an interview date in one cell pinned the interview on the earlier. Only
    the exact forms of _OTHER_DATE_RE lose; every other cell keeps its earliest date."""
    assert _scheduled(next_action) == [(want, True)]


def test_any_other_wording_keeps_the_earliest_date():
    """Generated cells with a call on 1/8 and a later date: none may show the later one."""
    leads = ["", "Prep for ", "Prep ", "Prep by ", "Finish the case by ", "Review ", "Send notes before "]
    events = ["interview", "call with Casey", "final panel", "/prep-interview, then onsite"]
    clocks = ["", " 2pm", " 14:00", " 2:00 PM PT", " at 2pm", " 10-11 AM"]
    ends = ["; update 1/9", ", update 1/9", ". Casey writes 1/9 9am", " - thank-you 1/9", "; decision 1/20"]
    cells = [cell + end for day in ("1/8", "Thu 1/8", "2026-01-08") for clock in clocks
             for event in events for end in ends
             for cell in [f"{lead}{day}{clock} {event}" for lead in leads]
             + [f"{lead}{day} {event}{clock}" for lead in leads]
             + [f"{event} {day}{clock}", f"{event} - {day}{clock}", f"{event}, {day}{clock}",
                f"{event} ({day}{clock})", f"{event} by {day}{clock}", f"{event} led by Casey {day}"]]
    assert len(set(cells)) > 5000
    assert [c for c in cells if _scheduled(c) != [("2026-01-08", True)]] == []


@pytest.mark.parametrize("next_action,stage,want", [
    # The interview is past the window: the prep date is a follow-up, not the interview.
    ("Prep by 1/8; interview 1/20", "Applied", [("2026-01-08", False)]),
    # A Stage event in the window then beats that follow-up.
    ("Prep by 1/8; onsite 1/20", "Interviewing - call 1/9", [("2026-01-09", True)]),
    # A real talk without an event word stays an event beside a later one.
    ("Chat with Casey 1/8; onsite 1/20", "Applied", [("2026-01-08", True)]),
    # With no better date the row is pinned as before, whatever the words around the date.
    ("Interview by 1/8", "Applied", [("2026-01-08", True)]),
    # A past interview does not turn the next date into a follow-up.
    ("Interview 1/5; prep 1/8", "Applied", [("2026-01-08", True)]),
    # The first and the last day of the window are inside it.
    ("Call 1/7", "Applied", [("2026-01-07", True)]),
    ("Call 1/10", "Applied", [("2026-01-10", True)]),
    ("Call 1/11", "Applied", []),
])
def test_a_prep_date_is_not_the_interview_itself(next_action, stage, want):
    assert _scheduled(next_action, stage) == want


# --- parse_networking_activity ---------------------------------------------------------

NET = ("## Contacts\n\n| Name | Company | Role | Relationship | Added | Last Interaction | Email |\n"
       "|---|---|---|---|---|---|---|\n"
       "| Sam Example | Acme Corp | PM | peer | 2026-01-01 | 2026-01-05 | — |\n"
       "| Lee Sample | Beta Inc | Eng |\n"
       "| Short Row | Gamma |\n"
       "| — | Delta | x | y |\n"
       "| Pat Nobody | Echo | x | y | z |\n"
       "Name Prose | Foxtrot | x | y |\n")
TODOS = "| Follow up: Sam Example | Med |\n| Ping Lee Sample, then Sam Example | Low |\n| Name Prose — | x |\n| Short Row | x |\n| — | x |\n"


def test_networking_activity_lists_real_contacts_named_in_todos_with_counts():
    # last_interaction is the Last Interaction column (cols[5]). Until 2026-10-30 this read
    # the Added column; the parser is now networking_read.parse_contacts.
    assert tdm.parse_networking_activity(NET, TODOS) == [
        {"name": "Sam Example", "company": "Acme Corp", "last_interaction": "2026-01-05",
         "pending_todos": 2},
        {"name": "Lee Sample", "company": "Beta Inc", "last_interaction": "", "pending_todos": 1},
    ]


def test_networking_activity_skips_the_header_even_when_todos_say_name():
    assert tdm.parse_networking_activity(NET, "Name and Company") == []


# --- second pass: the code the first run never reached --------------------------------

TOUCHES = ("#### 2026-01-07 | email (outbound) | before any heading\n"
           "### Sam Example — Acme Corp\n"
           "#### 2026-01-07 | email (outbound) | " + "x" * 130 + "\n"
           "#### 2026-01-06 | call (outbound) | yesterday\n"
           "### Lee Sample\n"
           "#### 2026-01-07 | linkedin (outbound) | hi\n"
           "#### 2026-01-07 | linkedin | a draft logged plain\n")


def test_networking_sends_today_for_named_contacts_only():
    assert tdm.outreach_sent_on("", TOUCHES, D) == [
        {"date": "2026-01-07", "type": "networking", "name": "Sam Example",
         "company": "Acme Corp", "channel": "email", "subject": "x" * 120,
         "source": "networking.md"},
        {"date": "2026-01-07", "type": "networking", "name": "Lee Sample", "company": "",
         "channel": "linkedin", "subject": "hi", "source": "networking.md"},
    ]


def test_memory_tier_counts_today_entries_but_not_routers(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    mem = proj / "memory"
    mem.mkdir(parents=True)
    for name in ("feedback_a.md", "MEMORY.md", "index-tools.md"):
        (mem / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(tdm, "claude_project_dir", lambda root: proj)
    out = tdm.scan_substantive_work(tmp_path, date.today())
    assert out["memories_today"] == 1 and out["memories_names"] == ["feedback_a"]


TODOS_MIN = ("# To-Dos\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n\n"
             "## Completed\n\n| Task | Priority | Completed | Notes |\n|---|---|---|---|\n")


def test_run_lists_a_row_once_and_each_networking_send_it_does_not_stand_for(tmp_path, capsys):
    import json
    outreach = ("| Date | Type | Channel | Recipient | Company | Subject | Status |\n|---|---|---|---|---|---|---|\n"
                "| 2026-01-07 | cold-outreach | email | Sam Example | Acme Corp | Hello | Sent |\n")
    net = ("### Sam Example — Acme Corp\n#### 2026-01-07 | email (outbound) | same send, logged twice\n"
           "### Lee Sample — Beta Inc\n#### 2026-01-07 | linkedin (outbound) | first\n"
           "#### 2026-01-07 | linkedin (outbound) | second\n")
    (tmp_path / "output").mkdir()
    tdm._run(TODOS_MIN, "", "## Active\n" + PIPE_HEAD, net, outreach, "", tmp_path / "output", tmp_path, D)
    out = json.loads(capsys.readouterr().out)
    # Two linkedin messages to Lee are two sends (before 2026-12-17 the name+channel
    # de-dupe listed one).
    assert [(o["name"], o["channel"], o["source"]) for o in out["outreach_sent_today"]] == [
        ("Sam Example", "email", "outreach-log"), ("Lee Sample", "linkedin", "networking.md"),
        ("Lee Sample", "linkedin", "networking.md")]
    assert [o["source"] for o in out["outreach_touches_today_from_networking"]] == [
        "networking.md", "networking.md"]


DIRECTED_TOUCHES = ("### Sam Example — Acme Corp\n"
                    "#### 2026-01-07 | email (outbound) | sent the deck\n"
                    "#### 2026-01-07 | email (inbound) | they asked for times\n"
                    "#### 2026-01-07 | linkedin-post (outbound) | hyphenated base\n")


def test_networking_sends_skip_inbound_and_keep_any_base_type():
    """An inbound entry is not a send. A hyphenated or multi-word base type is a send like
    any other (the old `\\w+` pattern dropped it; outreach_sends reads the direction only)."""
    assert [(t["channel"], t["subject"]) for t in tdm.outreach_sent_on("", DIRECTED_TOUCHES, D)] == [
        ("email", "sent the deck"), ("linkedin-post", "hyphenated base")]


def test_a_two_way_entry_is_an_outreach_send():
    """The user sent in it, so it is a send (2026-10-30 two-way decision)."""
    touches = tdm.outreach_sent_on(
        "", "### Sam Example — Acme Corp\n#### 2026-01-07 | text (two-way) | sent, then a reply\n", D)
    assert [(t["name"], t["channel"]) for t in touches] == [("Sam Example", "text")]