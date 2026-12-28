"""tests for the plan review: swarm_retro.plan_claims (one stub per claim of a swarm's brief) and
the part of `check` that refuses a retro while a claim has no tested verdict from another session.

The fixture is a small repo with a brief, a learnings map, a next item, a lesson row, a ruling and
two dated commits, so every test runs the real parsers. One table row per refusal."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import launch_swarm  # noqa: E402
import swarm_events  # noqa: E402
import swarm_retro as sr  # noqa: E402

KEY, SID, STEM = ("2026-12-23", ""), "1223", "122326"
AUTHOR = "aaaaaaaa-1111-4222-8333-444455556666"
REVIEWER = "bbbbbbbb-1111-4222-8333-444455556666"
WINDOW = "2026-12-23T17:00:00-08:00 to 2026-12-24T16:00:00-08:00"
NEXT = "data/workstreams/w.md next: Build the second half of the gate"

BRIEF = """# Swarm run 122326

Organizer: **org**

**Owner rulings this run builds (2026-12-23):**
- 13:35 (w.md:3): P4 to P6 of the audit approved; keep the old name (a; b) for now.
- 15:04 (w.md:9): "stop; then go" is the order.

## Ranked backlog

| Rank | Item | Moves | Evidence | Section |
|---|---|---|---|---|
| 1 | Tests fail at night | speed | w.md:1 | S1 |
| 2 | No push record | speed | w.md:2 | S2 |

## Sections

### S1: First | moves: speed

- **Outcome:** tests pass at any hour
- **Target:** the count prints 0
- **Done when:** the branch is READY

### S2: Second | moves: speed

- **Outcome:** each push is recorded
- **Target:** the count prints 1
- **Done when:** the record is on main
"""
MAP = ("id\tsource_line\tlearning\tdestination\ttier\n"
       "A1\tr.md:1\tquote every value\tBRIEF-SECTION:S1\tgate\n"
       "A2\tr.md:2\tdeferred work\tDEFER:swarm 9\t-\n"
       "A3\tr.md:3\trecord each push\tBRIEF-SECTION:S2+S1\trecord\n")
IDS = ["S1.outcome", "S1.target", "S1.done_when", "S2.outcome", "S2.target", "S2.done_when",
       "B1", "B2", "R1", "R2", "R3", "P4", "P5", "P6", "M.A1", "M.A3"]


def _git(repo, *a, at=None):
    env = {**os.environ, **({"GIT_COMMITTER_DATE": at, "GIT_AUTHOR_DATE": at} if at else {})}
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                          capture_output=True, text=True, check=True, env=env).stdout.strip()


def _workstream(action="Build the second half of the gate in swarm 9"):
    item = {"date": "2026-12-22", "action": action, "done_when": "the second half is on main"}
    return ("# Workstream: w\n\n| Field | Value |\n|---|---|\n| Status | OPEN |\n\n"
            f"```json next\n{json.dumps([item])}\n```\n\n## Log\n\n"
            "RULING Q7 | option: a | reason: drop the third part | window: w\n")


@pytest.fixture
def repo(tmp_path):
    """A swarm folder with a brief and a map; commits before, inside and after the window."""
    root = tmp_path / "repo"
    folder = root / "output" / f"swarm-{STEM}"
    folder.mkdir(parents=True)
    (folder / "brief.md").write_text(BRIEF)
    (folder / "LEARNINGS-MAP.tsv").write_text(MAP)
    (root / "data" / "workstreams").mkdir(parents=True)
    (root / "data" / "workstreams" / "w.md").write_text(_workstream())
    les = root / "output" / f"lessons-{SID}" / "lessons.jsonl"
    les.parent.mkdir(parents=True)
    les.write_text(json.dumps({"at": "2026-12-24T09:00:00+00:00", "swarm": SID, "session": "s-abc123",
                               "kind": "mistake", "lesson": "a lesson about the push record",
                               "new_rule": "feedback_new.md"}) + "\n")
    _git(root, "init", "-q", "-b", "main")
    for n, at in enumerate(("2026-12-23T10:00:00-08:00", "2026-12-24T10:00:00-08:00",
                            "2026-12-25T10:00:00-08:00")):
        _git(root, "commit", "-q", "--allow-empty", "-m", f"c{n}", at=at)
    return root


def _shas(root):
    """(before the last landing, the last landing in the window, after the window)."""
    return _git(root, "rev-list", "--reverse", "main").split()


def _path(root):
    return root / "output" / f"swarm-{STEM}" / "analysis" / "plan-review.jsonl"


def _rows(root):
    return [json.loads(x) for x in _path(root).read_text().splitlines()]


def _fill(root, **change):
    """plan-claims, then every row filled in; `change` replaces fields of the first row."""
    sr.plan_claims(SID, root)
    rows = [{**r, "evidence": "tools/x.py:1", "result": "1", "verdict": "MET", "reviewer": REVIEWER,
             "main_sha": _shas(root)[1]} for r in _rows(root)]
    rows[0].update(change)
    _save(root, rows)
    return rows


def _save(root, rows):
    _path(root).write_text("".join(json.dumps(r) + "\n" for r in rows))


def _retro(root, author=AUTHOR, line=True, window=WINDOW):
    p = _path(root)
    out = [f"Swarm: {SID}", f"Window: {window}"] + ([f"Author: {author}"] if author else [])
    if line:
        out.append(f"Plan review: `{p.relative_to(root)}` "
                   f"sha256:{hashlib.sha256(p.read_bytes()).hexdigest()}")
    return "\n".join(out) + "\n"


def _probs(root, **kw):
    return sr.plan_review_problems(_retro(root, **kw), SID, KEY, root)


# ------------------------------------------------------------------ the stubs
def test_one_stub_per_claim_of_the_brief(repo):
    res = sr.plan_claims(SID, repo)
    rows = _rows(repo)
    assert [r["id"] for r in rows] == IDS
    assert res["counts"] == {"section": 6, "backlog": 2, "ruling": 3, "proposal": 3, "map": 2}
    assert all(tuple(r) == sr.PLAN_FIELDS for r in rows)
    assert all(not r[f] for r in rows for f in sr.PLAN_FIELDS[3:])
    by = {r["id"]: r for r in rows}
    assert by["S2.target"]["claim"] == "the count prints 1"
    assert by["B2"]["claim"] == "No push record" and by["M.A3"]["claim"] == "record each push"


def test_a_ruling_clause_is_not_split_inside_parentheses_or_quotes(repo):
    sr.plan_claims(SID, repo)
    by = {r["id"]: r["claim"] for r in _rows(repo)}
    assert by["R1"].endswith("P4 to P6 of the audit approved")
    assert by["R2"] == "keep the old name (a; b) for now"
    assert by["R3"].endswith('"stop; then go" is the order')
    assert "P4 to P6" in by["P5"]


def test_the_source_names_the_brief_line(repo):
    sr.plan_claims(SID, repo)
    lines = BRIEF.splitlines()
    for r in _rows(repo):
        name, n = r["source"].rsplit(":", 1)
        if name.endswith("brief.md"):
            assert r["claim"].split(" [")[0] in lines[int(n) - 1], r


@pytest.mark.parametrize("block,rulings,proposals", [
    ("**Owner rulings this run builds:** the owner: go tonight; S1 first. RULING Q1 b: review first.", 3, 0),
    ("**Owner rulings this run builds:**\n\n- 13:35: P1, P2 and P9 approved", 1, 3),
    ("**Owner rulings this run builds:**\n- 13:35: P4 (P5 refused) moves to swarm 2", 1, 0),
    ("**Owner rulings this run builds:**\n- an open ( bracket; second", 2, 0),
    ("**Owner rulings this run builds:**\n- go tonight;; S1 first;", 2, 0),
    ("", 0, 0),
])
def test_ruling_blocks_in_each_shape(repo, block, rulings, proposals):
    old = BRIEF[BRIEF.index("**Owner rulings"):BRIEF.index("## Ranked")]
    p = repo / "output" / f"swarm-{STEM}" / "brief.md"
    p.write_text(BRIEF.replace(old, block + "\n\n"))
    c = sr.plan_claims(SID, repo)["counts"]
    assert (c["ruling"], c["proposal"]) == (rulings, proposals)


def test_each_ruling_on_a_sections_rulings_line_has_a_row(repo):
    """Grok round 1 F1: the line launch_swarm stamps on the launch event got no row, unsaid."""
    p = repo / "output" / f"swarm-{STEM}" / "brief.md"
    p.write_text(BRIEF.replace("- **Done when:** the branch is READY",
                               "- **Rulings:** Q121, Q122\n- **Done when:** the branch is READY"))
    res = sr.plan_claims(SID, repo)
    rows = {r["id"]: r for r in _rows(repo)}
    assert rows["S1.Q121"]["claim"] == "S1 builds RULING Q121" and "S1.Q122" in rows
    n = p.read_text().splitlines().index("- **Rulings:** Q121, Q122") + 1
    assert rows["S1.Q122"]["source"] == f"brief.md:{n}"
    assert res["counts"]["ruling"] == 5 and res["counts"]["section"] == 6
    _fill(repo)
    assert _probs(repo) == []
    _save(repo, [r for r in _rows(repo) if r["id"] != "S1.Q121"])
    assert _probs(repo) == ["plan review: S1.Q121: no row"]


def test_a_rulings_heading_with_no_ruling_is_an_error(repo):
    p = repo / "output" / f"swarm-{STEM}" / "brief.md"
    old = BRIEF[BRIEF.index("**Owner rulings"):BRIEF.index("## Ranked")]
    p.write_text(BRIEF.replace(old, "**Owner rulings this run builds:**\n\n"))
    with pytest.raises(ValueError, match="no ruling"):
        sr.plan_claims(SID, repo)


def test_a_rerun_keeps_filled_rows_and_marks_a_changed_claim(repo):
    _fill(repo)
    p = repo / "output" / f"swarm-{STEM}" / "brief.md"
    p.write_text(BRIEF.replace("the count prints 0", "the count prints 5"))
    sr.plan_claims(SID, repo)
    by = {r["id"]: r for r in _rows(repo)}
    assert by["S1.outcome"]["verdict"] == "MET"
    assert by["S1.target"]["verdict"] == "" and by["S1.target"]["claim"] == "the count prints 5"
    assert by["S1.target"]["previous"]["verdict"] == "MET"


def test_a_rerun_keeps_a_filled_row_whose_claim_left_the_brief(repo):
    """Round 1 F9: the reviewer's work stays in the file; an empty row for a dropped claim does not."""
    _fill(repo)
    rows = _rows(repo)
    assert rows[-1]["id"] == "M.A3" and rows[-2]["id"] == "M.A1"
    rows[-2]["verdict"] = ""
    _save(repo, rows)
    (repo / "output" / f"swarm-{STEM}" / "LEARNINGS-MAP.tsv").unlink()
    assert sr.plan_claims(SID, repo)["counts"]["map"] == 0
    assert _rows(repo)[-1] == rows[-1] and [r["id"] for r in _rows(repo)] == IDS[:-2] + ["M.A3"]


def test_a_map_the_brief_names_must_exist(repo):
    folder = repo / "output" / f"swarm-{STEM}"
    (folder / "LEARNINGS-MAP.tsv").unlink()
    assert sr.plan_claims(SID, repo)["counts"]["map"] == 0
    (folder / "brief.md").write_text(BRIEF + f"\nsee output/swarm-{STEM}/LEARNINGS-MAP.tsv\n")
    with pytest.raises(ValueError, match="LEARNINGS-MAP"):
        sr.plan_claims(SID, repo)


@pytest.mark.parametrize("old,new,needle", [
    ("- **Target:** the count prints 0\n", "", "S1 has no Target"),
    ("### S", "### X", "no section"),
])
def test_a_brief_the_review_cannot_read_is_an_error(repo, old, new, needle):
    (repo / "output" / f"swarm-{STEM}" / "brief.md").write_text(BRIEF.replace(old, new))
    with pytest.raises(ValueError, match=needle):
        sr.plan_claims(SID, repo)


# ------------------------------------------------------------------ the check
def test_a_complete_plan_review_passes(repo):
    _fill(repo)
    assert _probs(repo) == []


@pytest.mark.parametrize("change,needle", [
    ({"verdict": ""}, "S1.outcome: verdict"),
    ({"verdict": "DONE"}, "S1.outcome: verdict"),
    ({"evidence": " "}, "S1.outcome: no evidence"),
    ({"evidence": None}, "S1.outcome: no evidence"),
    ({"result": ""}, "S1.outcome: no result"),
    ({"claim": "tests pass"}, "S1.outcome: the claim is not the brief's"),
    ({"id": "S9.outcome"}, "S1.outcome: no row"),
    ({"id": "S1.target"}, "S1.target: 2 rows"),
    ({"reviewer": AUTHOR}, "retro author"),
    ({"reviewer": AUTHOR.upper()}, "retro author"),
    ({"reviewer": ""}, "S1.outcome: reviewer"),
    ({"reviewer": "S2"}, "S1.outcome: reviewer"),
    ({"main_sha": ""}, "S1.outcome: main_sha"),
    ({"main_sha": "0" * 40}, "S1.outcome: main_sha"),
    ({"verdict": "PARTLY"}, "S1.outcome: PARTLY needs a follow_up"),
    ({"verdict": "NOT MET"}, "S1.outcome: NOT MET needs a follow_up"),
    ({"verdict": "NOT MET", "follow_up": ["later"]}, "names no existing"),
    ({"verdict": "NOT MET", "follow_up": [5]}, "follow_up 5 names no existing"),
    ({"verdict": "NOT MET", "follow_up": [NEXT, "RULING Q8"]}, "'RULING Q8' names no existing"),
    ({"verdict": "MET", "follow_up": ["RULING Q8"]}, "'RULING Q8' names no existing"),
    ({"verdict": "NOT MET", "follow_up": ["lessons-1223/lessons.jsonl:2"]}, "names no existing"),
    ({"verdict": "NOT MET", "follow_up": ["data/workstreams/gone.md next: Build the second half"]},
     "names no existing"),
    ({"verdict": "NOT MET", "follow_up": ["data/workstreams/w.md next: Build the third half"]},
     "names no existing"),
    ({"verdict": "NOT MET", "follow_up": ["data/workstreams/w.md next: Build"]}, "names no existing"),
])
def test_each_row_defect_is_named(repo, change, needle):
    _fill(repo, **change)
    probs = _probs(repo)
    assert any(needle in p for p in probs), probs


def test_a_follow_up_that_is_not_a_list_is_one_problem(repo):
    _fill(repo, verdict="NOT MET", follow_up=NEXT)
    assert _probs(repo) == ["plan review: S1.outcome: follow_up must be a list"]


def test_a_brief_edited_into_an_unreadable_one_is_a_problem(repo):
    _fill(repo)
    p = repo / "output" / f"swarm-{STEM}" / "brief.md"
    p.write_text(BRIEF.replace("- **Target:** the count prints 0\n", ""))
    assert _probs(repo) == ["plan review: section S1 has no Target line"]


def test_each_main_sha_is_looked_up_in_git_once(repo, monkeypatch):
    _fill(repo)
    seen, real = [], sr._sha_problem
    monkeypatch.setattr(sr, "_sha_problem", lambda sha, last, root: seen.append(sha) or real(sha, last, root))
    assert _probs(repo) == [] and seen == [_shas(repo)[1]]


@pytest.mark.parametrize("change", [
    {"verdict": "NOT MET", "follow_up": [NEXT]},
    {"verdict": "PARTLY", "follow_up": ["lessons-1223/lessons.jsonl:1"]},
    {"verdict": "PARTLY", "follow_up": ["RULING Q7"]},
    {"verdict": "PARTLY", "follow_up": ["RULING Q7 a", NEXT]},
    {"verdict": "NOT TESTABLE NOW"},
])
def test_each_accepted_row_form(repo, change):
    _fill(repo, **change)
    assert _probs(repo) == []


@pytest.mark.parametrize("which,ok", [(0, False), (1, True), (2, True)])
def test_the_main_sha_is_the_last_landing_or_later(repo, which, ok):
    _fill(repo, main_sha=_shas(repo)[which])
    probs = _probs(repo)
    assert (probs == []) is ok, probs
    assert ok or any("older than the swarm's last landing" in p for p in probs)


def test_a_main_sha_off_main_is_refused(repo):
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "side", at="2026-12-26T10:00:00-08:00")
    _fill(repo)
    rows = _rows(repo)
    rows[0]["main_sha"] = _git(repo, "rev-parse", "side")
    _save(repo, rows)
    assert any("S1.outcome: main_sha" in p for p in _probs(repo))


@pytest.mark.parametrize("window", ["unknown", "2026-12-01T00:00:00-08:00 to 2026-12-02T00:00:00-08:00"])
def test_no_last_landing_in_the_window_is_a_problem(repo, window):
    _fill(repo)
    assert any("last landing" in p for p in _probs(repo, window=window))


@pytest.mark.parametrize("kw,needle", [
    ({"line": False}, "no 'Plan review:"), ({"author": None}, "no 'Author:"),
    ({"author": "org-3"}, "no 'Author:"),
])
def test_the_header_lines_are_required(repo, kw, needle):
    _fill(repo)
    assert any(needle in p for p in _probs(repo, **kw))


def test_an_edit_after_the_hash_is_refused(repo):
    _fill(repo)
    text = _retro(repo)
    _path(repo).write_text(_path(repo).read_text() + "\n")
    assert any("sha256" in p for p in sr.plan_review_problems(text, SID, KEY, repo))


def test_an_unreadable_line_is_a_problem(repo):
    _fill(repo)
    _path(repo).write_text(_path(repo).read_text() + "{not json\n")
    assert any("not a JSON object" in p for p in _probs(repo))


# ------------------------------------------------------------------ which swarms owe one
def test_an_earlier_swarm_owes_none_unless_it_opts_in(repo):
    text = f"Swarm: 1222\nWindow: {WINDOW}\n"
    old = ("2026-12-22", "")
    (repo / "output" / "swarm-122226").mkdir()
    (repo / "output" / "swarm-122226" / "brief.md").write_text(BRIEF)
    assert sr.plan_review_problems(text, "1222", old, repo) == []
    assert sr.plan_review_problems(text + "Plan review: none\n", "1222", old, repo)


def test_the_unfilled_template_line_opts_in_no_earlier_swarm(repo):
    """Grok round 1 F2: every retro is a copy of the template, so its own line cannot be the opt-in."""
    tpl = (ROOT / "framework" / "templates" / "swarm-retro.md").read_text()
    line = next(ln for ln in tpl.splitlines() if ln.startswith("Plan review:"))
    (repo / "output" / "swarm-122226").mkdir()
    (repo / "output" / "swarm-122226" / "brief.md").write_text(BRIEF)
    old = ("2026-12-22", "")
    assert sr.plan_review_problems(tpl, "1222", old, repo) == []
    assert sr.plan_review_problems(line.replace("PATH_TO_PLAN_REVIEW_JSONL", "analysis/x.jsonl") + "\n",
                                   "1222", old, repo)
    _fill(repo)
    assert any("Plan review" in p for p in sr.plan_review_problems(
        f"Swarm: {SID}\nWindow: {WINDOW}\nAuthor: {AUTHOR}\n{line}\n", SID, KEY, repo))


FRAME, OTHER = "frame-plan-20261223T170000-abcd1234.md", "plan.md"


@pytest.mark.parametrize("plans,owes", [
    ([], False),                    # a Workflow swarm: a gate event and no section launch
    ([FRAME], False), ([FRAME, FRAME], False),
    ([OTHER], True), ([FRAME, OTHER], True), ([None], True),
])
def test_a_swarm_with_no_brief_owes_none_unless_a_brief_section_was_launched(repo, plans, owes):
    """Grok round 1 F4: a --frame launch writes frame-plan-*.md, which holds no outcome or target."""
    folder = f"output/swarm-{STEM}"
    (repo / folder / "brief.md").unlink()
    sr.record_launch(repo, STEM, "workflow")
    for n, plan in enumerate(plans, 1):
        how = ({"source": "launch", "branch": "none", "prompt_path": "p.txt", "rulings": [],
                "opened": True, "brief_path": f"{folder}/{plan}"} if plan else
               {"source": "backfill", "transcript": "t.jsonl", "line": 1,   # its row names no plan
                "at_source": "2026-12-23T17:00:00-08:00"})
        swarm_events.append(repo, "launch", stem=STEM, section=f"S{n}", session=REVIEWER,
                            prompt_sha="0" * 64, **how)
    probs = sr.plan_review_problems(f"Swarm: {SID}\nWindow: {WINDOW}\n", SID, KEY, repo)
    assert any("brief.md" in p for p in probs) is owes, probs
    assert owes or probs == []


def test_another_swarms_brief_launch_does_not_make_this_one_owe(repo):
    (repo / "output" / f"swarm-{STEM}" / "brief.md").unlink()
    for stem, plan in ((STEM, FRAME), ("122426", "brief.md")):
        swarm_events.append(repo, "launch", stem=stem, section="S1", session=REVIEWER, prompt_sha="0" * 64,
                            source="launch", branch="none", prompt_path="p.txt",
                            brief_path=f"output/swarm-{stem}/{plan}", rulings=[], opened=True)
    assert sr.plan_review_problems(f"Swarm: {SID}\nWindow: {WINDOW}\n", SID, KEY, repo) == []


def test_a_frame_launch_does_not_excuse_a_swarm_that_has_a_brief(repo):
    swarm_events.append(repo, "launch", stem=STEM, section="S1", session=REVIEWER, prompt_sha="0" * 64,
                        source="launch", branch="none", prompt_path="p.txt",
                        brief_path=f"output/swarm-{STEM}/{FRAME}", rulings=[], opened=True)
    assert sr.plan_review_problems(f"Swarm: {SID}\nWindow: {WINDOW}\n", SID, KEY, repo)


# ------------------------------------------------------------------ the command and the gate
def test_cli_writes_the_stubs_and_check_prints_each_cited_item(repo, tmp_path, capsys):
    assert sr.main(["plan-claims", "--swarm", SID, "--root", str(repo)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok" and out["rows"] == len(IDS) and out["out"].endswith("plan-review.jsonl")
    _fill(repo, verdict="PARTLY", follow_up=[NEXT])
    (repo / "output" / f"swarm-{STEM}" / "RETRO.md").write_text(_retro(repo))
    sr.main(["check", "--swarm", SID, "--root", str(repo), "--memory-dir", str(tmp_path)])
    cited = json.loads(capsys.readouterr().out)["cited"]
    assert cited == [{"id": "S1.outcome", "claim": "tests pass at any hour", "follow_up": NEXT,
                      "says": "Build the second half of the gate in swarm 9"}]


@pytest.mark.parametrize("swarm,needle", [("1224", "no swarm 1224"), (SID, "no brief.md")])
def test_cli_error_is_json_and_rc_2(repo, capsys, swarm, needle):
    (repo / "output" / f"swarm-{STEM}" / "brief.md").unlink()
    assert sr.main(["plan-claims", "--swarm", swarm, "--root", str(repo)]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error" and needle in out["message"]


def test_launch_swarm_refuses_while_one_target_is_untested(repo, tmp_path, monkeypatch):
    """The launcher reads the plan review through check: only the plan review differs here."""
    monkeypatch.setattr(sr, "default_memory_dir", lambda: tmp_path)
    monkeypatch.setattr(sr, "_now", lambda: sr.to_utc("2026-12-28T12:00:00-08:00"))
    real = sr.check_text
    monkeypatch.setattr(sr, "check_text", lambda text, sid, root, mem, key=None, recount=True:
                        [p for p in real(text, sid, root, mem, key, recount) if p.startswith("plan review")])
    sr.record_launch(repo, STEM, "workflow")
    brief = repo / "output" / "swarm-122826" / "brief.md"
    brief.parent.mkdir()
    brief.write_text("# brief\n")
    retro = repo / "output" / f"swarm-{STEM}" / "RETRO.md"
    _fill(repo)
    retro.write_text(_retro(repo))
    assert launch_swarm.retro_problems(brief, repo) == []
    _fill(repo, verdict="")
    retro.write_text(_retro(repo))
    probs = launch_swarm.retro_problems(brief, repo)
    assert len(probs) == 1 and "S1.outcome: verdict" in probs[0], probs


def test_the_templates_name_what_check_reads():
    tpl = (ROOT / "framework" / "templates" / "swarm-plan-review.md").read_text()
    for word in sr.PLAN_VERDICTS + sr.PLAN_FIELDS + ("RETRO.md", "MORNING.md", "retro/"):
        assert word in tpl, word
    retro = (ROOT / "framework" / "templates" / "swarm-retro.md").read_text()
    assert "\nAuthor: " in retro and "\nPlan review: `" in retro


@pytest.mark.parametrize("fence", ["```", "~~~~"])
@pytest.mark.parametrize("real, want", [("Window: real\n", "real"), ("", None)])
def test_a_retro_header_in_a_fenced_example_is_not_the_header(fence, real, want):
    """The retro's side of Grok 3745.F1: the example's value was read as the retro's."""
    assert sr._field(f"{fence}\nWindow: example\n{fence}\n{real}", "Window") == want
