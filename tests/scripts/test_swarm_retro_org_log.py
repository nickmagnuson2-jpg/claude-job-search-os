"""swarm_retro.org_log: gaps over 30 minutes between the organizer's log entries, and actions on
record that no entry names. The retro check refuses a gap the retro does not explain
(data/workstreams/orchestration.md, next items of 2026-12-20 and 2026-12-23)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm_retro as T  # noqa: E402
from test_swarm_retro import _clock, _transcripts_root  # noqa: E402,F401  autouse fixtures

import learning_ledger as ll  # noqa: E402
import swarm_events  # noqa: E402

sr = T.sr
STEM, KEY = "122426", ("2026-12-24", "")
ORG = "job-search-org-122426-2"


def _at(hhmm: str) -> datetime:
    """A local time on the swarm's day, as the log's writer stamps it."""
    return datetime.strptime(f"2026-12-24 {hhmm}", "%Y-%m-%d %H:%M").astimezone()


def _log(root: Path, *entries) -> None:
    """Each entry is (HH:MM, title) or (HH:MM, title, body)."""
    p = root / sr.ORG_LOG
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Workstream: x\n\n" + "".join(
        f"## 2026-12-24 {e[0]} by `date` | {e[1]}\n{e[2] if len(e) > 2 else 'text'}\n\n" for e in entries))


def _rows(root: Path, rel, *rows) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)


def _launch(root: Path, section: str, hhmm: str, branch: str = "none") -> None:
    _rows(root, swarm_events.EVENTS, {"kind": "launch", "stem": STEM, "section": section, "source": "launch",
                                      "at": _at(hhmm).isoformat(), "branch": branch})


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "r"
    (r / "output" / f"swarm-{STEM}").mkdir(parents=True)
    T._git(r, "init", "-q", "-b", "main")        # heavy_grant reads the grants of a git checkout
    return r


def _run(root, since="10:00", until="10:20", **kw):
    return sr.org_log(KEY, root, _at(since), _at(until), **kw)


# ---------------------------------------------------------------- gaps
@pytest.mark.parametrize("stamps,want", [
    (["10:00", "10:30", "11:00"], []),                                   # 30 minutes is no gap
    (["10:00", "10:31", "11:00"], [("2026-12-24 10:00", 31)]),
    (["10:31", "11:00"], [("2026-12-24 10:00", 31)]),                    # the window's start counts
    (["10:00", "10:29"], [("2026-12-24 10:29", 31)]),                    # and its end
    ([], [("2026-12-24 10:00", 60)]),
    (["09:00", "10:00", "10:30", "11:00", "12:30"], []),                 # entries outside it do not
    (["10:45", "10:15", "11:00"], []),                                   # file order does not matter
])
def test_gaps_over_30_minutes_are_reported(root, stamps, want):
    _log(root, *[(s, "ORG: x") for s in stamps])
    assert [(g["start"], g["minutes"]) for g in _run(root, "10:00", "11:00")["gaps"]] == want


@pytest.mark.parametrize("title,counts", [
    ("ORG: x", True), ("S1: x", False), ("ORGANIZER x", False), ("S1: the ORG: said x", False)])
def test_only_the_organizers_own_entries_close_a_gap(root, title, counts):
    _log(root, ("10:20", title))
    assert (_run(root, "10:00", "10:40")["gaps"] == []) is counts


def test_the_seconds_of_the_window_start_do_not_drop_the_entry_of_its_minute(root):
    _log(root, ("10:00", "ORG: S1 launched"))
    out = sr.org_log(KEY, root, _at("10:00") + timedelta(seconds=40), _at("10:20"))
    assert out["gaps"] == []


# ---------------------------------------------------------------- actions with no entry
GRANT = {"kind": "suite", "worktree": "/w/a-1224", "granted_at": _at("10:05").isoformat(), "by": ORG}
PUSH = {"kind": "push_line_shown", "at": _at("10:05").isoformat(), "tip": "abcdef0123456789",
        "branches": [{"branch": "a-1224", "tip": "1234567890"}]}
ASKED = {"type": "asked", "id": "Q9", "at": _at("10:05").isoformat(), "by": ORG}
RESOLVED = {"type": "resolved", "id": "Q9", "at": _at("10:05").isoformat(), "window": ORG}
PARKED = {"section": "S3", "at": _at("10:05").isoformat(), "reason": "x"}
GRANTS, QUESTIONS = "output/heavy-grants/grants.jsonl", "data/run-manifest/questions.jsonl"
PARK_FILE = f"output/swarm-{STEM}/parked.jsonl"


@pytest.mark.parametrize("rel,row,action,named,unnamed", [
    (GRANTS, GRANT, "suite grant", "suite slot for a-1224", "suite slot for aa-1224"),
    (GRANTS, GRANT, "suite grant", "S2 gets the suite slot", "S22 gets the suite slot"),
    (swarm_events.EVENTS, PUSH, "push line", "push line for a-1224", "push line for aa-1224"),
    (swarm_events.EVENTS, PUSH, "push line", "push line at abcdef01", "push line at 12345678"),
    (QUESTIONS, ASKED, "question asked", "Q9 is asked", "Q99 is asked"),
    (QUESTIONS, RESOLVED, "question resolved", "Q9 ruled a", "Q8 ruled a"),
    (PARK_FILE, PARKED, "park", "S3 is parked", "S1 is parked"),
])
def test_an_action_needs_an_entry_that_names_it(root, rel, row, action, named, unnamed):
    _launch(root, "S2", "09:00", "a-1224")        # before the window: only its branch is used
    _rows(root, rel, row)
    _log(root, ("10:10", "ORG: x", named))
    assert _run(root)["unlogged"] == []
    _log(root, ("10:10", f"ORG: {named}"))        # the title counts too
    assert _run(root)["unlogged"] == []
    _log(root, ("10:10", "ORG: x", unnamed), ("10:11", "S2: x", named))
    assert [u["action"] for u in _run(root)["unlogged"]] == [action]


def test_reports_grant_without_org_log_entry(root):
    _rows(root, GRANTS, GRANT)
    _log(root, ("10:10", "ORG: nothing about it"))
    assert _run(root)["unlogged"] == [
        {"at": "2026-12-24 10:05", "action": "suite grant", "what": "a-1224"}]


def test_a_launch_needs_an_entry_that_names_the_section(root):
    _launch(root, "S1", "10:05")
    _log(root, ("10:04", "ORG: S1 opening"))
    assert _run(root)["unlogged"] == []
    _log(root, ("10:04", "ORG: S10 opening"))
    assert [u["what"] for u in _run(root)["unlogged"]] == ["S1"]


@pytest.mark.parametrize("entry,ok", [("09:35", True), ("09:34", False), ("10:35", True), ("10:36", False)])
def test_the_entry_is_within_30_minutes_of_the_action(root, entry, ok):
    _rows(root, GRANTS, GRANT)
    _log(root, (entry, "ORG: a-1224"))
    assert (_run(root, "09:30", "10:40")["unlogged"] == []) is ok


@pytest.mark.parametrize("rel,row", [
    (GRANTS, {**GRANT, "by": f"{STEM}-S4-2"}),                            # a section's own row
    (GRANTS, {**GRANT, "by": "job-search-org-122326-2"}),                 # another swarm's organizer
    (GRANTS, {**GRANT, "granted_at": None, "released_at": GRANT["granted_at"]}),
    (GRANTS, {**GRANT, "granted_at": _at("11:00").isoformat()}),          # outside the window
    (GRANTS, {**GRANT, "granted_at": "not a time"}),
    (QUESTIONS, {**ASKED, "by": f"{STEM}-S4-2"}),
    (QUESTIONS, {**ASKED, "type": "picked"}),
    (swarm_events.EVENTS, {**PUSH, "kind": "pushed"}),
    (swarm_events.EVENTS, {"kind": "launch", "stem": "122326", "section": "S1", "source": "launch",
                           "at": _at("10:05").isoformat()}),
])
def test_rows_that_are_no_action_of_this_organizer_are_left_out(root, rel, row):
    _rows(root, rel, row)
    _log(root, ("10:10", "ORG: x"))
    assert _run(root)["unlogged"] == []


def test_the_organizer_named_in_the_brief_counts_whatever_its_name(root):
    (root / "output" / f"swarm-{STEM}" / "brief.md").write_text("# x\n\nOrganizer: **Swarm**\n")
    _rows(root, GRANTS, {**GRANT, "by": "Swarm"})
    _log(root, ("10:10", "ORG: x"))
    assert len(_run(root)["unlogged"]) == 1


@pytest.mark.parametrize("call,action,what,named", [
    (("Agent", {"description": "read it", "prompt": "p"}), "child agent", "Agent", "one agent reads it"),
    (("Bash", {"command": "python3 tools/open_successor.py --org x"}), "handover", "open_successor.py",
     "hands over to x"),
])
def test_a_transcript_adds_agent_calls_and_handovers(root, tmp_path, call, action, what, named):
    """The output names the tool only: no text of the call, which can be private."""
    t = T._write(tmp_path / "org.jsonl", [
        T._asst(_at("10:05").isoformat(), "t1", *call),
        T._asst(_at("10:05").isoformat(), "t2", "Bash", {"command": "grep open_successor.py notes.md"}),
        {**(said := T._asst(_at("10:06").isoformat(), "t4", *call)), "message": {   # words, not a call
            **said["message"], "content": [{**b, "type": "text"} for b in said["message"]["content"]]}},
        T._asst(_at("11:05").isoformat(), "t3", *call)])
    _log(root, ("10:10", "ORG: x"))
    assert _run(root)["unlogged"] == []           # without the transcript they are not known
    assert _run(root, transcripts=[t])["unlogged"] == [
        {"at": "2026-12-24 10:05", "action": action, "what": what}]
    _log(root, ("10:10", "ORG: x", named))
    assert _run(root, transcripts=[t])["unlogged"] == []


# ---------------------------------------------------------------- the command
def _cli(root, capsys, *more):
    code = sr.main(["log-check", "--swarm", "1224", "--root", str(root), *more])
    return code, capsys.readouterr().out


def test_the_command_prints_nothing_when_clean(root, capsys):
    _launch(root, "S1", "10:00")
    _log(root, ("10:00", "ORG: S1 launched"))
    assert _cli(root, capsys, "--until", _at("10:20").isoformat()) == (0, "")


def test_the_command_reports_gaps_actions_and_what_it_does_not_check(root, capsys):
    _launch(root, "S1", "10:00")
    _log(root, ("10:00", "ORG: S2 launched"))
    code, out = _cli(root, capsys, "--until", _at("10:31").isoformat())
    d = json.loads(out)
    assert code == 1 and d["status"] == "problems"
    assert [g["minutes"] for g in d["gaps"]] == [31] and [u["what"] for u in d["unlogged"]] == ["S1"]
    assert d["not_checked"] == list(sr.LOG_NOT_CHECKED)


@pytest.mark.parametrize("ends_at,now,minutes", [
    ("11:00", "12:00", 60),        # the swarm ended: later silence is no gap
    ("11:00", "10:40", 40),        # it runs: up to now
    (None, "10:50", 50),
])
def test_the_default_window_runs_from_the_first_launch_to_now_or_the_end(root, capsys, monkeypatch,
                                                                         ends_at, now, minutes):
    row = {"kind": "launch", "stem": STEM, "section": "S1", "source": "launch", "at": _at("10:00").isoformat()}
    _rows(root, swarm_events.EVENTS, {**row, **({"ends_at": _at(ends_at).isoformat()} if ends_at else {})})
    _log(root, ("10:00", "ORG: S1 launched"))
    monkeypatch.setattr(sr, "_now", lambda: _at(now))
    code, out = _cli(root, capsys)
    assert code == 1 and [g["minutes"] for g in json.loads(out)["gaps"]] == [minutes]


def test_an_until_after_the_end_of_the_swarm_is_kept(root, capsys):
    """The morning landing comes after the swarm's end, and the retro template passes its time."""
    _rows(root, swarm_events.EVENTS, {"kind": "launch", "stem": STEM, "section": "S1", "source": "launch",
                                      "at": _at("10:00").isoformat(), "ends_at": _at("10:20").isoformat()})
    _log(root, ("10:00", "ORG: S1 launched"))
    code, out = _cli(root, capsys, "--until", _at("11:00").isoformat())
    assert code == 1 and [(g["start"][-5:], g["minutes"]) for g in json.loads(out)["gaps"]] == [("10:00", 60)]


@pytest.mark.parametrize("swarm", ["1224", "0101"])
def test_a_swarm_with_no_launch_or_no_folder_is_an_error(root, capsys, swarm):
    code = sr.main(["log-check", "--swarm", swarm, "--root", str(root)])
    assert code == 2 and json.loads(capsys.readouterr().out)["status"] == "error"


# ---------------------------------------------------------------- the retro check
WINDOW = "Window: 2026-12-24T10:00:00-08:00 to 2026-12-24T11:00:00-08:00\n"


def _retro(*rows) -> str:
    return WINDOW + "\n## Log gaps\n\n| Start | Why |\n|---|---|\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)


@pytest.fixture
def pst(monkeypatch):
    import time
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_refuses_retro_with_org_log_gap_over_30_min(pst, root):
    _launch(root, "S1", "10:00")
    _log(root, ("10:00", "ORG: x"), ("10:45", "ORG: y"))
    problems = sr.log_gap_problems(WINDOW, KEY, root)
    assert len(problems) == 1 and "2026-12-24 10:00" in problems[0] and "45 minutes" in problems[0]


@pytest.mark.parametrize("rows,ok", [
    ([("2026-12-24 10:00", "the Mac was restarted by the owner")], True),
    ([("2026-12-24 10:00", "restart")], False),                          # no reason worth the name
    ([("2026-12-24 10:00", "<why, in twenty characters>")], False),
    ([("2026-12-24 10:01", "the Mac was restarted by the owner")], False),
    ([], False),
])
def test_a_gap_needs_its_own_row_with_a_reason(pst, root, rows, ok):
    _launch(root, "S1", "10:00")
    _log(root, ("10:00", "ORG: x"), ("10:45", "ORG: y"))
    assert (sr.log_gap_problems(_retro(*rows), KEY, root) == []) is ok


def test_an_action_with_no_entry_does_not_refuse_the_retro(pst, root):
    _launch(root, "S1", "10:00")
    _log(root, ("10:00", "ORG: x"), ("10:30", "ORG: y"))
    assert sr.log_gap_problems(WINDOW, KEY, root) == []


@pytest.mark.parametrize("day,owes", [("2026-12-23", False), ("2026-12-24", True), ("2027-01-02", True)])
def test_the_start_date_is_inclusive_and_leaves_swarm_122326_out(pst, root, monkeypatch, day, owes):
    monkeypatch.setattr(sr, "first_launch", lambda r, k: _at("10:00"))
    assert bool(sr.log_gap_problems(WINDOW, (day, ""), root)) is owes


@pytest.mark.parametrize("text", ["", "Window: soon\n"])
def test_a_retro_with_no_readable_window_is_left_to_the_window_check(root, text):
    _launch(root, "S1", "10:00")
    assert sr.log_gap_problems(text, KEY, root) == []


def test_a_swarm_with_no_section_launch_has_no_organizer_log_to_check(root):
    assert sr.log_gap_problems(WINDOW, KEY, root) == []


def test_check_runs_the_gap_check(tmp_path, monkeypatch):
    root, mem = T._repo(tmp_path)
    monkeypatch.setattr(sr, "log_gap_problems", lambda text, key, r: ["a gap"])
    assert [p.endswith(": a gap") for p in sr.check("1203", root, mem)] == [True]


def test_the_template_carries_the_table_the_check_reads():
    text = (T.ROOT / "framework" / "templates" / "swarm-retro.md").read_text()
    assert f"## {sr.LOG_GAPS}" in text and "log-check" in text


# ---------------------------------------------------------------- the suite line
@pytest.mark.parametrize("by,want", [
    ({}, "Suite runs in window: 0 passed, 0 not passed"),
    ({"pass": 2, "fail": 3, "timeout": 1}, "Suite runs in window: 2 passed, 4 not passed")])
def test_the_timeline_counts_passed_suites_apart(by, want):
    assert want in sr.suite_line({"rows": sum(by.values()), "by_verdict": by})
