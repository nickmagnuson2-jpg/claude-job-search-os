"""A reply opens only when this session has read its thread (lesson build 2, 2026-12-27).

On 2026-10-28 a reply was written from a two-day-old copy while four later messages were in the
thread. gmail_fetch.py --search --body notes which threads a session was shown; open_draft.py
refuses a `Re:` draft whose thread is not in the note. Subjects are placeholders.
"""
import json
import os
import sys
import time

import pytest

from sent_support import TOOLS_DIR, draft_text, make_repo

sys.path.insert(0, str(TOOLS_DIR))
import gmail_fetch as gf  # noqa: E402
import open_draft as od  # noqa: E402

ME, OTHER = "session-1", "session-2"


@pytest.fixture
def note(tmp_path, monkeypatch):
    path = tmp_path / "mail-read.jsonl"
    monkeypatch.setenv("MAIL_READ_PATH", str(path))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", ME)
    return path


@pytest.fixture
def opener(tmp_path, monkeypatch, note):
    repo = make_repo(tmp_path)
    draft, opened = repo / ".pending-draft.txt", []
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "SOURCE_MARKER", str(repo / ".pending-draft.source"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    monkeypatch.setattr(od.webbrowser, "open", opened.append)
    monkeypatch.setattr(od, "copy_text_to_clipboard", lambda text: True)

    def run(**kw):
        draft.write_text(draft_text(**kw), encoding="utf-8")
        try:
            od.main()
            return 0
        except SystemExit as e:
            return e.code or 0
    run.opened, run.draft, run.repo = opened, draft, repo
    return run


class Gmail:
    """users().messages().list/get over messages with these subjects."""

    def __init__(self, *subjects):
        self.subjects = subjects

    def users(self):
        return self

    messages = users

    def list(self, **kw):
        self.answer = {"messages": [{"id": str(i)} for i in range(len(self.subjects))]}
        return self

    def get(self, id, **kw):
        self.answer = {"payload": {"headers": [{"name": "Subject", "value": self.subjects[int(id)]}]}}
        return self

    def execute(self):
        return self.answer


def read(*subjects, body=True):
    return gf.search_messages(Gmail(*subjects), "q", None, 25, body)


def test_a_reply_without_a_read_is_refused_and_nothing_happens(opener, capsys):
    assert opener(subject="Re: Intro") == 2
    out = capsys.readouterr().out
    assert "thread_not_read" in out and "gmail_fetch.py --all-mail --search" in out
    assert "--body" in out
    # It says what did not happen, how to find the thread, and what to do after.
    assert "the draft file was not consumed" in out and "subject without Re:" in out
    assert "then run this again" in out
    assert opener.opened == [] and opener.draft.exists()
    assert "Intro note" not in (opener.repo / "data" / "networking.md").read_text(encoding="utf-8")


def test_a_reply_opens_once_its_thread_was_read(opener, capsys):
    read("Lunch", "Re: Intro")
    assert opener(subject="RE: Re: intro") == 0
    assert len(opener.opened) == 1


def test_a_new_email_needs_no_read(opener):
    assert opener(subject="Intro") == 0


def test_a_personal_reply_needs_the_read_too(opener, monkeypatch):
    monkeypatch.setattr(od, "only_personal", lambda to: True)
    assert opener(subject="Re: Intro", contact="none") == 2
    read("Intro")
    assert opener(subject="Re: Intro", contact="none") == 0


@pytest.mark.parametrize("subjects, body", [(("Lunch",), True), (("Intro",), False), ((), True)])
def test_another_thread_or_a_search_without_bodies_does_not_count(note, subjects, body):
    read(*subjects, body=body)
    assert gf.thread_was_read("Re: Intro") is False


def test_a_read_by_another_session_does_not_count(note, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OTHER)
    read("Intro")
    assert gf.thread_was_read("Intro") is True
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", ME)
    assert gf.thread_was_read("Intro") is False


def test_a_read_counts_for_twelve_hours(note, monkeypatch):
    now = int(time.time())
    read("Intro")
    monkeypatch.setattr(gf.time, "time", lambda: now + 12 * 3600 - 60)
    assert gf.thread_was_read("Intro") is True
    monkeypatch.setattr(gf.time, "time", lambda: now + 12 * 3600 + 60)
    assert gf.thread_was_read("Intro") is False


def test_outside_a_session_nothing_is_noted_or_refused(note, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    read("Intro")
    assert not note.exists() and gf.thread_was_read("Intro") is True


def test_the_note_holds_no_subject_and_a_search_with_no_hit_writes_none(note):
    read()
    assert not note.exists()
    read("Private words", "Private words")
    text = note.read_text(encoding="utf-8")
    assert "Private" not in text and len(json.loads(text)["subjects"]) == 1


def test_damaged_lines_are_passed_over(note):
    note.write_text('not json\n[]\n{"session": "session-1"}\n{"session": "session-1", '
                    '"at": "x", "subjects": []}\n', encoding="utf-8")
    assert gf.thread_was_read("Intro") is False
    read("Intro")
    assert gf.thread_was_read("Intro") is True


def test_a_note_that_cannot_be_written_is_reported_and_the_search_still_counts(
        note, monkeypatch, capsys):
    monkeypatch.setenv("MAIL_READ_PATH", str(note.parent / "absent" / "x.jsonl"))
    assert read("Intro") == 1
    assert "not noted" in capsys.readouterr().err


def test_the_note_lives_in_the_main_checkout(monkeypatch, tmp_path):
    import vault_paths
    monkeypatch.delenv("MAIL_READ_PATH")
    monkeypatch.setattr(vault_paths, "main_checkout", lambda root: tmp_path)
    assert gf.mail_read_path() == tmp_path / "tools" / ".mail-read.jsonl"


def test_the_suite_never_points_at_the_real_note():
    assert os.environ["MAIL_READ_PATH"] and "CLAUDE_CODE_SESSION_ID" not in os.environ


def test_the_follow_up_skill_searches_the_mail_before_it_asks():
    text = (TOOLS_DIR.parent / ".claude/skills/follow-up/SKILL.md").read_text(encoding="utf-8")
    step = text.split("#### Step 1b", 1)[1].split("\n#### ", 1)[0]
    assert step.index("gmail_fetch.py --all-mail --search") < step.index("Did [Name] reply")
    assert "gmail_fetch.py" in text.split("allowed-tools:", 1)[1].split("\n", 1)[0]
