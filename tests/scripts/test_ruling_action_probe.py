"""Tests for tools/ruling_action_probe.py: owner rulings with no linked to-do or pipeline row.

Origin: Nick, 2026-12-02 14:30 (orchestration.md, item 4): "The fact that my 11/21 rulings never
turned into any action means: are there better ways to get action?" Nothing could tell a ruling
that became a to-do from one that did not, because no shared key linked them. The probe defines
the key (Q<n>, or <workstream stem>@<YYYY-MM-DD HH:MM> for an un-numbered ruling section) and
reports every owner ruling older than 24 hours that no row of data/job-todos.md or
data/job-pipeline.md cites.

All fixtures are synthetic; generic names only (public repo).
"""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import ruling_action_probe as rap  # noqa: E402

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

WORKSTREAM = """# Example workstream

## 2026-12-01 09:00 by `date` | RULINGS (Nick): two decisions on the example
1. YES: build the thing.
2. NO: the other thing.

## 2026-12-01 10:00 by `date` | RULINGS (Nick): linked one
1. YES: do the linked thing.

## 2026-12-01 11:00 by `date` | ORG note: not a ruling
- RULING (org 2f): an org ruling, not the owner's.

## 2026-12-01 12:00 by `date` | progress
- **RULING (Nick, AskUserQuestion in c0's window):** "Fix first" on item F1.

RULING Q7 | option: a | reason: Nick chose a | window: org x, Nick present 2026-12-01 13:00

## 2026-12-05 09:00 by `date` | RULING (Nick): too fresh to count
1. YES: something from this morning.
"""

TODOS = """# Job Search To-Dos

## Active

| Task | Priority | Due | Status | Notes |
| --- | --- | --- | --- | --- |
| Do the linked thing | High | 2026-12-03 | Pending | ruling example@2026-12-01 10:00 |
| Unrelated task | Low | — | Pending | no citation |

## Completed

| Task | Priority | Due | Status | Notes |
| --- | --- | --- | --- | --- |
| Act on Q7 | Med | 2026-12-02 | Done | done per Q7 |
"""

PIPELINE = """# Pipeline

| Company | Role | Stage | Notes |
| --- | --- | --- | --- |
| Example Co | Analyst | Applied | none |
"""


def make_root(tmp_path: Path, workstream=WORKSTREAM, todos=TODOS, pipeline=PIPELINE,
              questions="") -> Path:
    (tmp_path / "data" / "workstreams").mkdir(parents=True)
    (tmp_path / "data" / "run-manifest").mkdir(parents=True)
    (tmp_path / "data" / "workstreams" / "example.md").write_text(workstream, encoding="utf-8")
    (tmp_path / "data" / "job-todos.md").write_text(todos, encoding="utf-8")
    (tmp_path / "data" / "job-pipeline.md").write_text(pipeline, encoding="utf-8")
    (tmp_path / "data" / "run-manifest" / "questions.jsonl").write_text(questions, encoding="utf-8")
    return tmp_path


def keys(rows):
    return sorted(r["key"] for r in rows)


def test_unlinked_owner_ruling_is_reported_and_linked_one_is_not(tmp_path):
    out = rap.probe(make_root(tmp_path), now=NOW)
    # 09:00 section: Nick, no to-do cites it -> unlinked.
    # 10:00 section: cited by an Active to-do -> linked.
    # 12:00 section: a Nick marker line, no citation -> unlinked.
    # Q7: cited by a Completed to-do -> linked.
    assert keys(out["unlinked"]) == ["example@2026-12-01 09:00", "example@2026-12-01 12:00"]
    assert "example@2026-12-01 10:00" in keys(out["linked"])
    assert "Q7" in keys(out["linked"])
    assert out["unlinked_count"] == 2


def test_org_rulings_are_not_owner_rulings(tmp_path):
    out = rap.probe(make_root(tmp_path), now=NOW)
    every = keys(out["unlinked"]) + keys(out["linked"]) + keys(out["fresh"])
    assert "example@2026-12-01 11:00" not in every


def test_a_ruling_younger_than_24_hours_is_fresh_not_unlinked(tmp_path):
    out = rap.probe(make_root(tmp_path), now=NOW)
    assert keys(out["fresh"]) == ["example@2026-12-05 09:00"]
    # Exactly at the boundary: 24h old counts as old.
    out = rap.probe(make_root(tmp_path / "b"), now=datetime(2026, 12, 6, 9, 0,
                                                             tzinfo=rap.LOCAL_TZ))
    assert "example@2026-12-05 09:00" in keys(out["unlinked"])


def test_a_pipeline_row_citing_the_key_links_it(tmp_path):
    pipe = PIPELINE + "| Other Co | PM | Applied | per ruling example@2026-12-01 09:00 |\n"
    out = rap.probe(make_root(tmp_path, pipeline=pipe), now=NOW)
    assert "example@2026-12-01 09:00" in keys(out["linked"])


def test_a_citation_outside_a_table_row_does_not_link(tmp_path):
    todos = TODOS + "\nprose mentioning example@2026-12-01 09:00 outside any row\n"
    out = rap.probe(make_root(tmp_path, todos=todos), now=NOW)
    assert "example@2026-12-01 09:00" in keys(out["unlinked"])


def test_q_id_is_whole_word(tmp_path):
    todos = TODOS.replace("done per Q7", "done per Q71").replace("Act on Q7", "Act on it")
    out = rap.probe(make_root(tmp_path, todos=todos), now=NOW)
    assert "Q7" in keys(out["unlinked"])


def test_resolved_question_event_is_a_ruling_dated_by_its_at(tmp_path):
    q = json.dumps({"type": "resolved", "id": "Q9", "at": "2026-12-01T20:00:00+00:00",
                    "option": "b", "file": "data/workstreams/example.md"}) + "\n"
    out = rap.probe(make_root(tmp_path, questions=q), now=NOW)
    assert "Q9" in keys(out["unlinked"])
    q = json.dumps({"type": "resolved", "id": "Q9", "at": "2026-12-05T11:00:00+00:00",
                    "option": "b"}) + "\n"
    out = rap.probe(make_root(tmp_path / "b", questions=q), now=NOW)
    assert "Q9" in keys(out["fresh"])


def test_q_id_seen_in_a_line_and_an_event_counts_once(tmp_path):
    q = json.dumps({"type": "resolved", "id": "Q7", "at": "2026-12-01T21:00:00+00:00"}) + "\n"
    out = rap.probe(make_root(tmp_path, questions=q), now=NOW)
    every = [r["key"] for r in out["unlinked"] + out["linked"] + out["fresh"]]
    assert every.count("Q7") == 1


def test_since_drops_older_rulings(tmp_path):
    out = rap.probe(make_root(tmp_path), now=NOW, since="2026-12-01T11:30")
    assert keys(out["unlinked"]) == ["example@2026-12-01 12:00"]


def test_missing_files_degrade_to_empty_not_a_crash(tmp_path):
    (tmp_path / "data").mkdir()
    out = rap.probe(tmp_path, now=NOW)
    assert out["unlinked_count"] == 0


def test_cli_json_and_line_exit_zero(tmp_path):
    root = make_root(tmp_path)
    tool = REPO_ROOT / "tools" / "ruling_action_probe.py"
    r = subprocess.run([sys.executable, str(tool), "--repo-root", str(root), "--json",
                        "--now", NOW.isoformat()], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["unlinked_count"] == 2
    r = subprocess.run([sys.executable, str(tool), "--repo-root", str(root),
                        "--now", NOW.isoformat()], capture_output=True, text=True)
    assert r.returncode == 0
    assert r.stdout.splitlines()[0].startswith("rulings without action: 2 ")


def test_standup_collector_runs_the_probe():
    import standup_collect as sc
    argv = sc.commands("2026-01-02")["ruling_action"]
    assert argv[0] == "tools/ruling_action_probe.py"
    assert "--json" in argv


def test_standup_skill_names_the_ruling_line():
    text = (REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    assert "ruling_action" in text


# --- Mutation survivors (batch B, 2026-12-02): each test below pins one behaviour the
# first suite left unchecked. Fixtures stay synthetic. ---

def _ws(body):
    return "# Example workstream\n\n" + body


def test_a_ruling_inside_a_code_fence_is_not_counted(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | notes\n```\n- RULING (Nick): quoted in a fence\n```\n")
    out = rap.probe(make_root(tmp_path, workstream=ws), now=NOW)
    assert out["unlinked_count"] == 0 and out["fresh_count"] == 0


def test_two_nick_marker_lines_in_one_section_count_once(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | progress\n- RULING (Nick): first.\n"
             "- RULING (Nick): second.\n")
    out = rap.probe(make_root(tmp_path, workstream=ws), now=NOW)
    assert keys(out["unlinked"]) == ["example@2026-12-01 09:00"]


def test_a_nick_marker_under_a_nick_ruling_heading_counts_once(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | RULING (Nick): heading\n- RULING (Nick): line.\n")
    out = rap.probe(make_root(tmp_path, workstream=ws), now=NOW)
    assert [r["key"] for r in out["unlinked"]] == ["example@2026-12-01 09:00"]


def test_a_q_line_naming_nick_is_only_its_q_key(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | queue\nRULING Q3 | option: a | reason: Nick chose a\n")
    out = rap.probe(make_root(tmp_path, workstream=ws), now=NOW)
    assert keys(out["unlinked"]) == ["Q3"]


def test_bad_and_non_resolved_queue_lines_are_skipped(tmp_path):
    q = ("not json\n"
         + json.dumps({"type": "asked", "id": "Q4", "at": "2026-12-01T20:00:00+00:00"}) + "\n"
         + json.dumps({"type": "resolved", "at": "2026-12-01T20:00:00+00:00"}) + "\n"
         + json.dumps(["a list"]) + "\n"
         + json.dumps({"type": "resolved", "id": "Q5"}) + "\n")
    out = rap.probe(make_root(tmp_path, workstream=_ws(""), questions=q), now=NOW)
    every = out["unlinked"] + out["linked"] + out["fresh"]
    assert [r["key"] for r in every] == ["Q5"] and every[0]["at"] is None


def test_the_queue_answer_time_wins_over_the_heading_stamp(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | queue\nRULING Q6 | option: a\n")
    q = json.dumps({"type": "resolved", "id": "Q6", "at": "2026-12-05T11:00:00+00:00"}) + "\n"
    out = rap.probe(make_root(tmp_path, workstream=ws, questions=q), now=NOW)
    assert keys(out["fresh"]) == ["Q6"]


def test_a_queue_event_without_a_time_keeps_the_heading_stamp(tmp_path):
    ws = _ws("## 2026-12-01 09:00 by `date` | queue\nRULING Q6 | option: a\n")
    q = json.dumps({"type": "resolved", "id": "Q6"}) + "\n"
    out = rap.probe(make_root(tmp_path, workstream=ws, questions=q), now=NOW)
    assert [r["at"] for r in out["unlinked"]] == ["2026-12-01T09:00:00-08:00"]


def test_an_undated_q_line_takes_the_date_of_a_later_dated_sighting(tmp_path):
    ws = _ws("RULING Q8 | option: a\n")
    root = make_root(tmp_path, workstream=ws)
    (root / "data" / "workstreams" / "zeta.md").write_text(
        _ws("## 2026-12-01 09:00 by `date` | queue\nRULING Q8 | option: a\n"), encoding="utf-8")
    out = rap.probe(root, now=NOW)
    assert [(r["key"], r["at"]) for r in out["unlinked"]] == [("Q8", "2026-12-01T09:00:00-08:00")]
    # A second undated sighting does not erase a dated one.
    (root / "data" / "workstreams" / "zz.md").write_text(_ws("RULING Q8 | option: b\n"),
                                                         encoding="utf-8")
    out = rap.probe(root, now=NOW)
    assert [r["at"] for r in out["unlinked"]] == ["2026-12-01T09:00:00-08:00"]


def test_recent_is_fourteen_days_and_unlinked_is_newest_first(tmp_path):
    ws = _ws("## 2026-11-01 09:00 by `date` | RULING (Nick): old\n1. yes.\n\n"
             "## 2026-12-01 09:00 by `date` | RULING (Nick): new\n1. yes.\n\n"
             "## 2026-11-25 09:00 by `date` | RULING (Nick): middle\n1. yes.\n")
    out = rap.probe(make_root(tmp_path, workstream=ws), now=NOW)
    assert [r["key"] for r in out["unlinked"]] == ["example@2026-12-01 09:00",
                                                   "example@2026-11-25 09:00",
                                                   "example@2026-11-01 09:00"]
    assert [r["recent"] for r in out["unlinked"]] == [True, True, False]
    assert out["unlinked_recent_count"] == 2
    # Exactly 14 days old is still recent.
    edge = rap.probe(make_root(tmp_path / "b", workstream=ws),
                     now=datetime(2026, 11, 15, 9, 0, tzinfo=rap.LOCAL_TZ))
    assert [r["recent"] for r in edge["unlinked"] if r["key"].endswith("11-01 09:00")] == [True]


def test_main_returns_zero_and_prints_each_unlinked_ruling(tmp_path, capsys):
    root = make_root(tmp_path)
    assert rap.main(["--repo-root", str(root), "--now", NOW.isoformat()]) == 0
    lines = capsys.readouterr().out.splitlines()
    # The whole block: the summary, then every unlinked ruling, newest first, and nothing else
    # (Codex 2296.F1: checking lines[1] alone let a loop that printed one row pass).
    assert lines[0] == "rulings without action: 2 (last 14 days: 2; linked 2; fresh 1)"
    assert [ln.split(" | ")[:2] for ln in lines[1:]] == [
        ["  example@2026-12-01 12:00", "data/workstreams/example.md:14"],
        ["  example@2026-12-01 09:00", "data/workstreams/example.md:3"],
    ]
    assert rap.main(["--repo-root", str(root), "--json", "--now", NOW.isoformat()]) == 0


def test_a_section_key_links_as_a_substring_even_glued_to_a_word(tmp_path):
    """Only a Q<n> key needs a whole word (Q7 must not match Q71). A section key is matched
    as a substring, so a row that glues it to a following word still links it (Codex 2286.F1:
    the allowlist entry that called the word-boundary mutant equivalent was false)."""
    todos = TODOS.replace("ruling example@2026-12-01 10:00 |", "ruling example@2026-12-01 10:00followup |")
    assert "10:00followup" in todos
    out = rap.probe(make_root(tmp_path, todos=todos), now=NOW)
    assert "example@2026-12-01 10:00" in keys(out["linked"])


def test_workstream_rulings_returns_one_row_per_section_key(tmp_path):
    """workstream_rulings' own contract, not only merge()'s: one row per section key, the
    first one seen kept (org ruling 2026-12-02 on Fable F1/F2: the dedupe is the function's)."""
    ws = _ws("## 2026-12-01 09:00 by `date` | RULING (Nick): heading\n- RULING (Nick): line.\n\n"
             "## 2026-12-01 10:00 by `date` | progress\n- RULING (Nick): first.\n"
             "- RULING (Nick): second.\n- RULING (Nick): third.\n")
    rows = rap.workstream_rulings(make_root(tmp_path, workstream=ws))
    assert [(r["key"], r["text"]) for r in rows] == [
        ("example@2026-12-01 09:00", "## 2026-12-01 09:00 by `date` | RULING (Nick): heading"),
        ("example@2026-12-01 10:00", "- RULING (Nick): first."),
    ]
