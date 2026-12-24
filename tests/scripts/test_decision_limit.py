"""Tests for decision_write's limit on open questions during a swarm (S8, swarm 122326).

Generic fixtures only (public repo). The live swarm is a brief whose 'Ends at' is ahead of the
tool's clock plus a launch row in the swarm events file.
"""
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import decision_write as dw  # noqa: E402
import swarm_events  # noqa: E402

LAUNCH = "2027-01-02T08:00:00+00:00"
BEFORE = "2027-01-02T07:59:59+00:00"
DURING = "2027-01-02T09:00:00+00:00"
END = "2027-01-03T16:00-08:00"            # 2027-01-04T00:00:00Z
FOLDER = "swarm-010227"


@pytest.fixture
def main(tmp_path):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True)
    for name in ("alpha-work", "orchestration"):
        (ws / f"{name}.md").write_text(f"# Workstream: {name}\n", encoding="utf-8")
    return root


def brief(root, folder=FOLDER, ends=END):
    d = root / "output" / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "brief.md").write_text(f"# Swarm\n\nOrganizer: **org-1**\nEnds at: {ends}\n\n## Rules\n\nx\n",
                                encoding="utf-8")
    return d


def launch(root, at=LAUNCH, stem="010227", source="launch"):
    p = swarm_events.events_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {"kind": "launch", "stem": stem, "source": source, "at": at}
    if source == "backfill":
        row = {**row, "at": "2030-01-01T00:00:00+00:00", "at_source": at}
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


@pytest.fixture
def swarm(main):
    brief(main)
    launch(main)
    return main


@pytest.fixture
def clock(monkeypatch):
    def at(value):
        monkeypatch.setattr(dw, "now", lambda: value)
    at(DURING)
    return at


def run(root, capsys, *argv):
    code = dw.main(["--repo-root", str(root), *argv])
    out = capsys.readouterr().out
    try:
        return code, json.loads(out), out
    except ValueError:
        return code, None, out


def add(root, capsys, n, *extra, cls="scope", plain="Which part goes first?"):
    return run(root, capsys, "add", "--owner", "alpha-work", "--class", cls,
               "--question", f"Question number {n}?", "--option", "a: yes", "--option", "b: no",
               "--acts", "the owner acts", "--predict", "a", "--predict-reason", "r",
               "--rests-on", "data/workstreams/alpha-work.md:1", "--if-nothing", "it waits",
               "--group", "policy", *(["--plain", plain] if plain is not None else []), *extra)


def resolve(root, capsys, qid):
    code, data, out = run(root, capsys, "resolve", qid, "--same-reason", "--option", "a",
                          "--reason", "ok", "--window", "w1")
    assert code == 0, out


def queue(root):
    p = root / "data" / "run-manifest" / "questions.jsonl"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def fill(root, capsys, n=3, start=1):
    for i in range(start, start + n):
        code, _, out = add(root, capsys, i)
        assert code == 0, out


# ---------------------------------------------------------------- the limit

def test_the_limit_is_three():
    assert dw.IN_FLIGHT_CAP == 3


@pytest.mark.parametrize("dry", [(), ("--dry-run",)])
def test_refuses_question_over_in_flight_cap(swarm, capsys, clock, dry):
    fill(swarm, capsys)
    before = queue(swarm)
    code, data, out = add(swarm, capsys, 4, *dry)
    assert code == 1 and data["code"] == "too_many_open", out
    assert data["open"] == ["Q1", "Q2", "Q3"]
    assert queue(swarm) == before


def test_the_refusal_names_the_next_step(swarm, capsys, clock):
    fill(swarm, capsys)
    msg = add(swarm, capsys, 4)[1]["message"]
    for part in ("Q1, Q2, Q3", "write this question and its default in "
                 f"output/{FOLDER}/NEEDS-OWNER.md", "go on with the default",
                 "register it when a place frees up", "--urgent"):
        assert part in msg, msg


def test_a_resolved_question_frees_its_place(swarm, capsys, clock):
    fill(swarm, capsys)
    resolve(swarm, capsys, "Q2")
    assert add(swarm, capsys, 4)[0] == 0
    assert add(swarm, capsys, 5)[1]["open"] == ["Q1", "Q3", "Q4"]


def test_the_limit_counts_every_owner(swarm, capsys, clock):
    fill(swarm, capsys)
    code, data, _ = add(swarm, capsys, 4, "--owner", "org")
    assert code == 1 and data["code"] == "too_many_open"


@pytest.mark.parametrize("asked_at,refused", [(BEFORE, False), (LAUNCH, True)])
def test_only_questions_since_the_first_launch_count(swarm, capsys, clock, asked_at, refused):
    launch(swarm, "2027-01-02T08:30:00+00:00")      # a later launch does not move the start
    clock(asked_at)
    # At the launch second the swarm is live, so the three are inside its count.
    fill(swarm, capsys)
    clock(DURING)
    assert (add(swarm, capsys, 4)[0] == 1) is refused


def test_a_backfilled_launch_row_is_dated_by_its_source_time(main, capsys, clock):
    brief(main)
    launch(main, source="backfill")
    fill(main, capsys)
    assert add(main, capsys, 4)[1]["code"] == "too_many_open"


@pytest.mark.parametrize("case", ["no brief", "no launch", "other launch", "ended", "at the end"])
def test_no_live_swarm_means_no_limit(main, capsys, clock, case):
    if case != "no brief":
        brief(main)
    if case == "other launch":
        launch(main, stem="010127")
    elif case not in ("no brief", "no launch"):
        launch(main)
    clock({"ended": "2027-01-04T00:00:01+00:00",
           "at the end": "2027-01-04T00:00:00+00:00"}.get(case, DURING))
    fill(main, capsys, 4)


def test_the_last_second_of_the_swarm_still_has_the_limit(swarm, capsys, clock):
    clock("2027-01-03T23:59:59+00:00")
    fill(swarm, capsys)
    assert add(swarm, capsys, 4)[1]["code"] == "too_many_open"


LATER_END = "2027-01-05T16:00-08:00"


def test_a_later_brief_with_no_launch_row_leaves_the_limit_on(swarm, capsys, clock):
    """The next swarm's brief is written while this swarm runs."""
    brief(swarm, "swarm-010427", LATER_END)
    assert add(swarm, capsys, 1, plain=None)[1].get("code") == "plain_required"
    fill(swarm, capsys)
    code, data, out = add(swarm, capsys, 4)
    assert code == 1 and data["code"] == "too_many_open", out
    assert f"output/{FOLDER}/NEEDS-OWNER.md" in data["message"]
    assert missing(swarm, capsys) == ["Q1", "Q2", "Q3"]


@pytest.mark.parametrize("other,ends,want", [
    ("swarm-010427", LATER_END, "swarm-010427"),
    ("swarm-010127", "2027-01-02T16:00-08:00", FOLDER),
    ("swarm-010427", "2027-01-02T16:00-08:00", FOLDER),
])
def test_of_two_launched_swarms_the_one_that_ends_last_counts(swarm, capsys, clock, other, ends,
                                                              want):
    brief(swarm, other, ends)
    launch(swarm, stem=other[len("swarm-"):])
    fill(swarm, capsys)
    assert f"output/{want}/NEEDS-OWNER.md" in add(swarm, capsys, 4)[1]["message"]


# ---------------------------------------------------------------- urgent

def test_an_urgent_question_passes_and_its_reason_is_sealed(swarm, capsys, clock):
    fill(swarm, capsys)
    code, data, out = add(swarm, capsys, 4, "--urgent", " the offer ends tonight ")
    assert code == 0, out
    assert data["question"]["urgent"] == "the offer ends tonight"
    e = json.loads(queue(swarm).splitlines()[-1])
    assert e["urgent"] == "the offer ends tonight" and dw.record_sealed(e)


def test_an_urgent_question_takes_no_place(swarm, capsys, clock):
    for i in (1, 2):
        assert add(swarm, capsys, i, "--urgent", "it blocks a landing")[0] == 0
    fill(swarm, capsys, 3, start=3)
    assert add(swarm, capsys, 6)[1]["open"] == ["Q3", "Q4", "Q5"]


@pytest.mark.parametrize("value", ["", "  "])
def test_urgent_needs_a_reason(swarm, capsys, clock, value):
    code, data, _ = add(swarm, capsys, 1, "--urgent", value)
    assert code == 1 and data["code"] == "blank_field" and "--urgent" in data["message"]
    assert queue(swarm) == ""


# ---------------------------------------------------------------- plain words

@pytest.mark.parametrize("plain,code", [(None, "plain_required"), ("", "blank_field"),
                                        ("  ", "blank_field")])
def test_refuses_question_without_plain_words(swarm, capsys, clock, plain, code):
    rc, data, _ = add(swarm, capsys, 1, plain=plain)
    assert rc == 1 and data["code"] == code and "--plain" in data["message"]
    assert queue(swarm) == ""


def test_an_urgent_question_needs_plain_words_too(swarm, capsys, clock):
    assert add(swarm, capsys, 1, "--urgent", "now", plain=None)[1]["code"] == "plain_required"


def test_a_round_cap_question_needs_no_plain_words_but_takes_a_place(swarm, capsys, clock):
    """review_rounds.ASK_COMMAND prints an add for this class with no --plain."""
    fill(swarm, capsys, 2)
    assert add(swarm, capsys, 3, cls="round-cap", plain=None)[0] == 0
    assert add(swarm, capsys, 4, cls="round-cap", plain=None)[1]["code"] == "too_many_open"


def test_outside_a_swarm_plain_words_are_optional(main, capsys, clock):
    assert add(main, capsys, 1, plain=None)[0] == 0
    assert add(main, capsys, 2, plain=" ")[1]["code"] == "blank_field"


def test_every_listing_shows_the_plain_words(swarm, capsys, clock):
    add(swarm, capsys, 1, plain=" Ship it now? ")
    assert run(swarm, capsys, "show", "Q1")[1]["question"]["plain"] == "Ship it now?"
    assert run(swarm, capsys, "list", "--json")[1]["open"][0]["plain"] == "Ship it now?"
    assert "    plain: Ship it now?\n" in run(swarm, capsys, "list")[2]


def test_the_text_list_prints_no_plain_line_for_an_older_question(main, capsys, clock):
    add(main, capsys, 1, plain=None)
    assert "plain:" not in run(main, capsys, "list")[2]


# ---------------------------------------------------------------- shown at any hour

@pytest.mark.parametrize("at", ["2027-01-03T07:00:00+00:00", "2027-01-02T11:00:00+00:00",
                                "2027-01-02T17:00:00+00:00"])
def test_a_question_is_shown_at_any_hour(swarm, capsys, clock, at):
    """23:00, 03:00 and 09:00 Pacific. The owner's ruling of 2026-12-23: every open question is
    shown whenever the owner writes in the organizer window."""
    clock(at)
    assert add(swarm, capsys, 1)[0] == 0
    assert run(swarm, capsys, "show", "Q1")[0] == 0
    assert run(swarm, capsys, "list", "--json")[1]["open"][0]["id"] == "Q1"


# ---------------------------------------------------------------- check: the owner's page

def missing(root, capsys):
    code, data, out = run(root, capsys, "check")
    hits = [x for x in data["problems"] if "NEEDS-OWNER.md" in x]
    assert data["problems"] == hits, out
    assert code == (1 if hits else 0)
    return [x.split(":")[0] for x in hits]


@pytest.mark.parametrize("pages,want", [
    ({}, ["Q1"]),
    ({"NEEDS-OWNER.md": "| Q1 | ship it? |"}, []),
    ({"MORNING.md": "Q1: ship it?"}, []),
    ({"NEEDS-OWNER.md": "| Q12 | another |"}, ["Q1"]),
    ({"NOTES.md": "Q1"}, ["Q1"]),
    ({"NEEDS-OWNER.md": "Q1\n| row 9 | Not registered: which page? | default: the first |"}, []),
])
def test_check_reports_an_open_question_missing_from_the_owners_page(swarm, capsys, clock, pages,
                                                                     want):
    add(swarm, capsys, 1)
    for name, text in pages.items():
        (swarm / "output" / FOLDER / name).write_text(text, encoding="utf-8")
    assert missing(swarm, capsys) == want


def test_check_ignores_resolved_and_older_questions(swarm, capsys, clock):
    clock(BEFORE)
    add(swarm, capsys, 1)
    clock(DURING)
    add(swarm, capsys, 2)
    resolve(swarm, capsys, "Q2")
    assert missing(swarm, capsys) == []


def test_check_reports_an_urgent_question_too(swarm, capsys, clock):
    add(swarm, capsys, 1, "--urgent", "now")
    assert missing(swarm, capsys) == ["Q1"]


def test_check_asks_for_no_page_once_the_swarm_has_ended(swarm, capsys, clock):
    add(swarm, capsys, 1)
    clock("2027-01-05T00:00:00+00:00")
    assert missing(swarm, capsys) == []
