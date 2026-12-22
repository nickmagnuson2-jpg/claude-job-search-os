"""The owner's grant past the round cap, tested against tools/review_rounds.py's own functions.

test_land_branch_round_grant.py reaches round_cap_grant only through land_branch, which keeps
its own copy until it imports review_rounds (brief 122026 S2 Do 2). A mutant in review_rounds'
grant logic therefore survived that file (mutation report 41026106: 27 of 37 survivors at lines
153-211). This file runs the same table, built by the same helpers, against
review_rounds.round_cap_grant, question_binds, names_branch and one_named_at directly (org
ruling (i), 2026-12-20).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import review_rounds as rr  # noqa: E402
from test_land_branch_round_grant import (  # noqa: E402
    BRANCH, CAP_Q, LEGACY_Q, ORG, REFUSED, TIP, TOPIC, build, ruling)


def grant(tools: Path, tip: str = TIP):
    return rr.round_cap_grant(tools.parent, BRANCH, tip)


# ---------------------------------------------------------------- round_cap_grant
@pytest.mark.parametrize("kw", [c[1] for c in REFUSED], ids=[c[0] for c in REFUSED])
def test_no_valid_grant_returns_none(tmp_path, kw):
    tools, _ = build(tmp_path, **kw)
    assert grant(tools) is None


GRANTED = [
    ("legacy topic question naming the branch", {}),
    ("round-cap question naming the branch at a prefix of the tip",
     dict(topics=(), cls="round-cap", question=CAP_Q)),
    ("round-cap question naming the full tip",
     dict(topics=(), cls="round-cap", question=f"Branch {BRANCH} at {TIP} had 4 rounds. Land it?")),
    ("ruling naming the full tip", dict(line=ruling(names=f"{BRANCH} at {TIP}"))),
    ("ruling ending the name with a full stop", dict(line=ruling(names=f"{BRANCH} at 0ebf77fb."))),
    ("capitalised land option label", dict(options=["A: Land it now", "B: shelve it"])),
]


@pytest.mark.parametrize("kw", [c[1] for c in GRANTED], ids=[c[0] for c in GRANTED])
def test_a_valid_grant_returns_the_question_id(tmp_path, kw):
    tools, _ = build(tmp_path, **kw)
    assert grant(tools) == "Q127"


def test_a_later_tip_voids_the_grant(tmp_path):
    tools, _ = build(tmp_path)
    assert grant(tools, tip="1234567" + "0" * 33) is None


def test_a_line_moved_down_still_grants(tmp_path):
    tools, _ = build(tmp_path)
    wf = tools.parent / ORG
    wf.write_text("inserted\n" + wf.read_text(encoding="utf-8"), encoding="utf-8")
    assert grant(tools) == "Q127"


def test_a_second_asked_event_for_the_id_voids_the_grant(tmp_path):
    """Two `asked` events for one id: which question the owner read is not known."""
    tools, _ = build(tmp_path)
    qf = tools.parent / "data" / "run-manifest" / "questions.jsonl"
    lines = qf.read_text(encoding="utf-8").splitlines()
    qf.write_text("\n".join([lines[0]] + lines) + "\n", encoding="utf-8")
    assert grant(tools) is None


def test_a_non_dict_event_line_is_skipped(tmp_path):
    tools, _ = build(tmp_path)
    qf = tools.parent / "data" / "run-manifest" / "questions.jsonl"
    qf.write_text("[1, 2]\n" + qf.read_text(encoding="utf-8"), encoding="utf-8")
    assert grant(tools) == "Q127"


def test_a_question_whose_options_cannot_be_read_is_skipped(tmp_path):
    """A sealed question with a non-string option raises inside the read (TypeError from the
    option pattern); that question is skipped, not a crash and not a grant (mutation
    99159dc0 survivor at the except's `continue`)."""
    tools, _ = build(tmp_path, options=["A: land it as is", 5])
    assert grant(tools) is None


def test_no_questions_file_returns_none(tmp_path):
    tools, _ = build(tmp_path)
    (tools.parent / "data" / "run-manifest" / "questions.jsonl").unlink()
    assert grant(tools) is None


# ---------------------------------------------------------------- question_binds
def q(question, cls="round-cap", topics=None):
    d = {"question": question, "class": cls}
    if topics is not None:
        d["not_answered"] = {"topics": list(topics)}
    return d


BINDS = [
    ("round-cap, branch at tip prefix", q(CAP_Q), True),
    ("round-cap, branch at full tip", q(f"{BRANCH} at {TIP}"), True),
    ("round-cap, another branch", q("other at 0ebf77fb"), False),
    ("round-cap, another sha", q(f"{BRANCH} at 1234567"), False),
    ("round-cap, no sha", q(LEGACY_Q), False),
    ("round-cap, two names", q(f"{BRANCH} at 0ebf77fb and other at 1234567"), False),
    ("round-cap, question not a string", q(None), False),
    ("legacy topic, names the branch", q(LEGACY_Q, cls="x", topics=(TOPIC,)), True),
    ("legacy topic, longer branch name", q(f"{BRANCH}-2 had 4", cls="x", topics=(TOPIC,)), False),
    ("legacy topic, branch absent", q("a branch had 4", cls="x", topics=(TOPIC,)), False),
    ("other topic, names the branch", q(LEGACY_Q, cls="x", topics=("other",)), False),
    ("no topic, names the branch", q(LEGACY_Q, cls="x"), False),
    ("not_answered not a dict", dict(q(LEGACY_Q, cls="x"), not_answered=[TOPIC]), False),
    ("not_answered with no topics", dict(q(LEGACY_Q, cls="x"), not_answered={}), False),
]


@pytest.mark.parametrize("qd,want", [(c[1], c[2]) for c in BINDS], ids=[c[0] for c in BINDS])
def test_question_binds(qd, want):
    assert rr.question_binds(qd, BRANCH, TIP) is want


# ---------------------------------------------------------------- names_branch, one_named_at
NAMES = [
    ("alone", BRANCH, True),
    ("in a sentence", f"land {BRANCH} now", True),
    ("before a full stop", f"land {BRANCH}.", True),
    ("as a prefix of a longer name", f"{BRANCH}-2", False),
    ("followed by a path part", f"{BRANCH}/sub", False),
    ("followed by a dotted part", f"{BRANCH}.v2", False),
    ("as a suffix of a longer name", f"old-{BRANCH}", False),
    ("after a slash", f"origin/{BRANCH}", False),
    ("absent", "nothing here", False),
    ("text None", None, False),
]


@pytest.mark.parametrize("text,want", [(c[1], c[2]) for c in NAMES], ids=[c[0] for c in NAMES])
def test_names_branch(text, want):
    assert rr.names_branch(text, BRANCH) is want


ONE = [
    ("one", f"{BRANCH} at 0ebf77fb", (BRANCH, "0ebf77fb")),
    ("none", "no name here", None),
    ("two", f"{BRANCH} at 0ebf77fb, other at 1234567", None),
    ("sha too short", f"{BRANCH} at 0ebf77", None),
    ("sha run into a letter", f"{BRANCH} at 0ebf77fbz", None),
    ("text None", None, None),
]


@pytest.mark.parametrize("text,want", [(c[1], c[2]) for c in ONE], ids=[c[0] for c in ONE])
def test_one_named_at(text, want):
    assert rr.one_named_at(text) == want
