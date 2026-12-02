"""The three voice guardrail pages say what the hooks do after voice-corpus-1129.

Each user's voice rules come from that user's own mail: no Voice Gate means only the
user's phrase list; the weekend check runs only on an opt-in line; the shipped phrase
table ships empty and private rows live in data/. Each test pins a sentence a user
reads, and where it can, checks the sentence against the code it describes.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_banned_phrase as cbp  # noqa: E402
import check_draft_voice as cdv  # noqa: E402

GUARDRAILS = REPO_ROOT / "docs" / "guardrails"


def _page(name: str) -> str:
    return (GUARDRAILS / f"{name}.md").read_text(encoding="utf-8")


# --- check_draft_voice -------------------------------------------------------

def test_draft_voice_page_says_no_gate_means_only_your_phrase_list():
    text = _page("check_draft_voice")
    assert "Without that section, only your own phrase list" in text
    assert "No other user's rules apply, the owner's included." in text


def test_draft_voice_page_no_longer_says_the_owners_rules_apply():
    text = _page("check_draft_voice")
    assert "the owner's rules apply" not in text
    assert "user-loop-1129" not in text  # landed on main; the Depends line goes


def test_draft_voice_no_gate_judges_by_the_phrase_list_alone():
    """The sentence above, against the code: no gate rows, no user rows -> clean."""
    assert cdv.body_violations("I genuinely liked it; truly.", None, []) == []


# --- check_draft_pleasantry --------------------------------------------------

def test_pleasantry_page_says_it_runs_only_on_the_opt_in_line():
    text = _page("check_draft_pleasantry")
    assert "It runs only if the `## Voice Gate` section of your" in text
    assert "`pleasantry-check: on`" in text
    assert "Without that line it never runs" in text


def test_pleasantry_page_says_how_to_turn_it_on_and_off():
    text = _page("check_draft_pleasantry")
    assert "add that line to your Voice Gate section yourself" in text
    assert "To turn it off, remove the line." in text


def test_pleasantry_page_opt_in_literal_is_the_one_the_hook_reads(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text("# Voice\n\n## Voice Gate\n\npleasantry-check: on\n", encoding="utf-8")
    assert cdv.pleasantry_opted_in(ref) is True
    ref.write_text("# Voice\n\n## Voice Gate\n\n", encoding="utf-8")
    assert cdv.pleasantry_opted_in(ref) is False


# --- check_banned_phrase -----------------------------------------------------

def test_banned_phrase_page_says_the_shipped_list_ships_with_no_rows():
    text = _page("check_banned_phrase")
    assert "`tools/mannered-phrases.txt` ships with no rows" in text


def test_banned_phrase_page_names_the_private_table():
    text = _page("check_banned_phrase")
    assert "`data/mannered-phrases.txt` (private, not in git)" in text
    assert "you edit it by hand" in text


def test_banned_phrase_page_drops_the_stale_sentences():
    text = _page("check_banned_phrase")
    assert "one shipped phrase only" not in text
    assert "user-loop-1129" not in text


def test_banned_phrase_page_scope_sentence():
    text = _page("check_banned_phrase")
    assert "only rows marked `all` apply" in text


def test_shipped_table_really_ships_with_no_rows():
    """The page's claim, against the shipped file the hook loads."""
    assert cbp.load_table(cbp.TABLE_PATH, allow_empty=True) == []


def test_authored_rows_stand_down_on_the_users_own_files():
    """The scope sentence, against scope_covers."""
    assert cbp.scope_covers("all", "data/goals.md") is True
    assert cbp.scope_covers("authored", "data/goals.md") is False
