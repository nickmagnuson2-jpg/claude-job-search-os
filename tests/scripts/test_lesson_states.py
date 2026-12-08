"""Q97 part 1 (owner ruling 2026-12-04): every swarm-lesson record gets exactly one state.

Before this, memory_write.plan_lesson_bumps skipped every lesson that named no rule
(`if r["match"] == "none": continue`) and the ledger marked no swarm lesson due, so 1,744 of
1,850 live records were invisible to both. learning_ledger.classify_swarm_lessons is now the
one classifier; the planner consumes its states. Fixture rules and lessons are invented.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import learning_ledger as ll  # noqa: E402

SESSION = "proj-a1-abc123"


def rule(mem: Path, name: str, *, occ="1", reopen_at="2", promoted="no", terminal="false",
         raw: str | None = None) -> Path:
    p = mem / name
    if raw is not None:
        p.write_text(raw, encoding="utf-8")
        return p
    occ_line = "" if occ is None else f"  occurrences: {occ}\n"
    ro = "" if reopen_at is None else f"  reopen_at: {reopen_at}\n"
    p.write_text(f'---\nname: {name[:-3]}\ndescription: "an invented rule"\nmetadata:\n'
                 f'  node_type: memory\n  type: feedback\n{occ_line}  promoted: "{promoted}"\n'
                 f'  terminal: {terminal}\n  reopen_gate: "REOPEN on the 2nd fire"\n{ro}'
                 f'  last_cited: 2026-11-01\n---\n\nBody of the rule.\n', encoding="utf-8")
    return p


def jsonl(repo: Path, swarm: str, rows: list[dict]) -> Path:
    f = repo / "output" / f"lessons-{swarm}" / "lessons.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return f


def row(swarm: str, lesson: str, rule_name: str | None = None, kind="mistake",
        at="2026-12-02T22:00:00+00:00", disposition: tuple | None = None) -> dict:
    r = {"at": at, "swarm": swarm, "session": SESSION, "kind": kind, "lesson": lesson}
    if rule_name:
        r["rule"] = rule_name
    if disposition:
        r["disposition"] = ll.make_disposition(*disposition, SESSION, at)
    return r


def md(repo: Path, folder: str, name: str, text: str) -> Path:
    f = repo / "output" / folder / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


@pytest.fixture
def mem(tmp_path):
    d = tmp_path / "mem"
    d.mkdir()
    return d


def states(repo, mem):
    return {r["ref"]: r for r in ll.read_swarm_lessons(repo, mem)}


# ------------------------------------------------------------------ the no-rule row (red on main)

def test_a_new_no_rule_row_is_to_nick_and_due(tmp_path, mem):
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "A lesson that names no rule at all.")])
    r = states(repo, mem)["output/lessons-1202/lessons.jsonl:1"]
    assert r["state"] == "to_nick"
    assert r["reason"] == "names no rule"
    assert r["due"] is True


def test_an_old_no_rule_row_is_to_nick_open_and_not_due(tmp_path, mem):
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Old.** names no rule.\n")
    r = states(repo, mem)["output/lessons-1128/a.md#1"]
    assert (r["state"], r["due"], r["disposition"]) == ("to_nick", False, ll.DISPOSITION_OPEN)


def test_the_due_date_is_the_swarm_id_not_the_rows_own_date(tmp_path, mem):
    """org note 2199.F12: a 1201 row written on 12-03 is an old row (undisposed agrees)."""
    repo = tmp_path / "repo"
    jsonl(repo, "1201", [row("1201", "Written late for an old swarm.", at="2026-12-03T01:00:00+00:00")])
    jsonl(repo, "1202", [row("1202", "Written for the first required swarm.",
                             at="2026-12-02T01:00:00+00:00")])
    s = states(repo, mem)
    assert s["output/lessons-1201/lessons.jsonl:1"]["due"] is False
    assert s["output/lessons-1202/lessons.jsonl:1"]["due"] is True   # the control


def test_the_ledger_counts_new_no_rule_rows_as_due_and_old_ones_separately(tmp_path, mem):
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "First new lesson with no rule."),
                         row("1202", "Second new lesson with no rule.")])
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Old.** no rule.\n"
                                     "2. **Old two.** no rule.\n3. **Old three.** no rule.\n")
    lane = ll.collect(repo, mem)["lanes"]["swarm-lessons"]
    assert lane["due"] == 2
    assert lane["open_pre_cutoff"] == 3
    assert lane["states"] == {"to_nick": 5}


def test_summary_json_carries_the_swarm_lessons_due_and_pre_cutoff_count(tmp_path, mem):
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "A new lesson with no rule named.")])
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Old.** no rule.\n")
    import subprocess
    p = subprocess.run([sys.executable, str(REPO / "tools" / "learning_ledger.py"),
                        "--memory-dir", str(mem), "--repo-root", str(repo), "--json", "--summary"],
                       capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    out = json.loads(p.stdout)
    lane = out["lanes"]["swarm-lessons"]
    assert (lane["due"], lane["open_pre_cutoff"]) == (1, 1)
    assert out["due_total"] >= 1


def test_the_text_summary_prints_the_swarm_lesson_states(tmp_path, mem):
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "A new lesson with no rule named.")])
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Old.** no rule.\n")
    import subprocess
    p = subprocess.run([sys.executable, str(REPO / "tools" / "learning_ledger.py"),
                        "--memory-dir", str(mem), "--repo-root", str(repo)],
                       capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert "swarm-lessons states: to_nick 2 (due 1, before 2026-12-02 1)" in p.stdout


# ------------------------------------------------------------------ the writer refusal (red on main)

def test_a_target_with_no_occurrences_goes_to_nick_with_that_reason(tmp_path, mem):
    rule(mem, "reference_no_count.md", occ=None)
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md",
       "Last updated: 2026-11-28\n\n1. **Fire.** reference_no_count.md fired again.\n")
    r = states(repo, mem)["output/lessons-1128/a.md#1"]
    assert r["state"] == "to_nick"
    assert "occurrences" in r["reason"] and "writer would refuse" in r["reason"]


def test_a_fire_that_would_reach_two_with_no_reopen_at_goes_to_nick(tmp_path, mem):
    rule(mem, "feedback_no_number.md", occ="1", reopen_at=None)
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md",
       "Last updated: 2026-11-28\n\n1. **Fire.** feedback_no_number.md fired.\n")
    r = states(repo, mem)["output/lessons-1128/a.md#1"]
    assert r["state"] == "to_nick" and "reopen_at" in r["reason"]


def test_a_second_folders_bump_on_the_same_rule_counts_the_first(tmp_path, mem):
    """occ 0 with no reopen_at: the first bump makes 1 (accepted), the second would make 2
    (refused). The planner must see the pending bump, or it proposes a bump the writer refuses."""
    rule(mem, "feedback_zero.md", occ="0", reopen_at=None)
    repo = tmp_path / "repo"
    md(repo, "lessons-1127", "a.md", "Last updated: 2026-11-27\n\n1. **Fire.** feedback_zero.md.\n")
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Fire.** feedback_zero.md.\n")
    s = states(repo, mem)
    assert s["output/lessons-1127/a.md#1"]["state"] == "bump"
    assert s["output/lessons-1128/a.md#1"]["state"] == "to_nick"


@pytest.mark.parametrize("shape", ["no_occurrences", "string_occurrences", "negative",
                                   "no_frontmatter", "bad_yaml", "no_number_at_two",
                                   "accepts", "terminal_no_number", "closed_no_number",
                                   "bool_occurrences", "flow_metadata", "quoted_key",
                                   "anchor", "commented_count"])
def test_fire_refusal_agrees_with_record_fire(tmp_path, mem, shape, monkeypatch):
    """The predictor and the writer, on the same file: refusal iff record_fire refuses."""
    import memory_frontmatter as mf
    p = {
        "no_occurrences": lambda: rule(mem, "reference_a.md", occ=None),
        "string_occurrences": lambda: rule(mem, "feedback_a.md", occ='"two"'),
        "negative": lambda: rule(mem, "feedback_a.md", occ="-1"),
        "no_frontmatter": lambda: rule(mem, "feedback_a.md", raw="no block here\n"),
        "bad_yaml": lambda: rule(mem, "feedback_a.md", raw="---\na: [unclosed\n---\nbody\n"),
        "no_number_at_two": lambda: rule(mem, "feedback_a.md", occ="1", reopen_at=None),
        "accepts": lambda: rule(mem, "feedback_a.md", occ="1", reopen_at="3"),
        "terminal_no_number": lambda: rule(mem, "feedback_a.md", occ="1", reopen_at=None,
                                           terminal="true"),
        "closed_no_number": lambda: rule(mem, "feedback_a.md", occ="1", reopen_at=None,
                                         promoted="hook, 2026-11-01"),
        "bool_occurrences": lambda: rule(mem, "feedback_a.md", occ="true"),
        # Shapes only the writer's re-read refuses (mutation survivor, 2026-12-04): each reads
        # cleanly and has a count and a reopen_at, and the rewrite does not re-read the same.
        "flow_metadata": lambda: rule(mem, "feedback_a.md", raw='---\nname: a\nmetadata: '
                                      '{occurrences: 1, reopen_at: 3, promoted: "no"}\n---\nb\n'),
        "quoted_key": lambda: rule(mem, "feedback_a.md", raw='---\nname: a\nmetadata:\n'
                                   '  "occurrences": 1\n  reopen_at: 3\n  promoted: "no"\n---\nb\n'),
        "anchor": lambda: rule(mem, "feedback_a.md", raw='---\nname: a\nmetadata:\n'
                               '  occurrences: &n 1\n  reopen_at: 3\n  last: *n\n'
                               '  promoted: "no"\n---\nb\n'),
        "commented_count": lambda: rule(mem, "feedback_a.md", raw='---\nname: a\noccurrences: 1 # c\n'
                                        'reopen_at: 3\npromoted: "no"\n---\nb\n'),
    }[shape]()
    predicted = ll.fire_refusal(p)
    copy = tmp_path / "copy" / p.name
    copy.parent.mkdir()
    shutil.copy(p, copy)
    for sib in mem.iterdir():
        if sib.name != p.name:
            shutil.copy(sib, copy.parent / sib.name)
    monkeypatch.setenv("CLAUDECODE", "1")
    try:
        mf.record_fire(copy, "2026-12-04: a fixture fire")
        refused = False
    except mf.WriteRefused:
        refused = True
    assert bool(predicted) is refused, (shape, predicted)


def test_fire_refusal_reports_an_unreadable_file_instead_of_crashing(tmp_path, mem):
    p = mem / "feedback_bin.md"
    p.write_bytes(b"---\noccurrences: 1\n---\n\xff\xfe\n")
    assert ll.fire_refusal(p)


# ------------------------------------------------------------------ conservation

def _synthetic_tree(tmp_path, mem):
    """One record of every shape the classifier branches on, md and jsonl, old and new."""
    rule(mem, "feedback_ok.md", occ="1", reopen_at="3")
    rule(mem, "feedback_two.md", occ="1", reopen_at="3")
    rule(mem, "reference_no_count.md", occ=None)
    rule(mem, "feedback_cited.md", occ="2", reopen_at="3")
    p = mem / "feedback_cited.md"
    p.write_text(p.read_text(encoding="utf-8") + "\nFire from output/lessons-1129b/b.md#1\n",
                 encoding="utf-8")
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n"
       "1. **Fire.** feedback_ok.md fired.\n"
       "2. **Again.** feedback_ok.md fired again in the same swarm.\n"
       "3. **Two.** feedback_ok.md or feedback_two.md.\n"
       "4. **New.** Captured as feedback_ok.md.\n"
       "5. **None.** names no rule.\n"
       "6. **Refused.** reference_no_count.md fired.\n")
    md(repo, "lessons-misc", "a.md", "# x\n\n1. **Undated.** feedback_two.md fired.\n"
                                     "2. **Undated none.** nothing named.\n")
    md(repo, "lessons-1129b", "b.md", "Last updated: 2026-11-29\n\n1. **Cited.** feedback_cited.md.\n")
    md(repo, "lessons-1202", "c.md", "Last updated: 2026-12-02\n\n1. **New md.** no rule named.\n")
    f = jsonl(repo, "1202", [
        row("1202", "New jsonl lesson with no rule."),
        row("1202", "A validated approach for the rule.", "feedback_two.md", kind="validated"),
        row("1202", "A fire of the ok rule in 1202.", "feedback_ok.md"),
        row("1202", "Dropped with a reason long enough.", disposition=("drop", "covered by a finding row")),
        row("1202", "Fixed by a commit in this swarm.", disposition=("fixed", "abc1234")),
    ])
    with f.open("a", encoding="utf-8") as fh:
        fh.write("{not json\n")
    return repo


def test_every_record_gets_exactly_one_known_state_on_a_synthetic_tree(tmp_path, mem):
    repo = _synthetic_tree(tmp_path, mem)
    recs = ll.read_swarm_lessons(repo, mem)
    assert len(recs) == 16
    assert all(r["state"] in ll.LESSON_STATES for r in recs)
    c = Counter(r["state"] for r in recs)
    assert sum(c.values()) == len(recs)
    assert set(c) == set(ll.LESSON_STATES)   # every state reached at least once
    assert all(r["reason"] for r in recs if r["state"] in ("to_nick", "disposed", "dropped"))
    lane = ll.collect(repo, mem, contract=False)["lanes"]["swarm-lessons"]
    assert sum(lane["states"].values()) == lane["records"] == 16
    assert lane["due"] == sum(1 for r in recs if r["due"])
    # Contract on: the lane is due for its own due records plus the refs contract_check refuses.
    refused = {c["ref"] for c in ll.contract_check(ll._read_all(repo, mem), repo, mem)
               if c["lane"] == "swarm-lessons" and c["reasons"]}
    on = ll.collect(repo, mem, contract=True)["lanes"]["swarm-lessons"]
    assert refused and on["records"] == 16
    assert on["due"] == sum(1 for r in recs if r["due"] or r["ref"] in refused)


def test_only_to_nick_records_are_due(tmp_path, mem):
    repo = _synthetic_tree(tmp_path, mem)
    recs = ll.read_swarm_lessons(repo, mem)
    assert sum(r["due"] for r in recs) == 6   # not vacuous: six to_nick records are due
    for r in recs:
        if r["due"]:
            assert r["state"] == "to_nick", r


def test_a_defect_row_and_an_undated_record_are_to_nick_and_due(tmp_path, mem):
    """A record whose swarm date cannot be read is not 'older': it stays visible as due."""
    repo = _synthetic_tree(tmp_path, mem)
    s = states(repo, mem)
    defect = s["output/lessons-1202/lessons.jsonl:6"]
    assert (defect["state"], defect["due"]) == ("to_nick", True)
    assert defect["reason"].startswith("row defect")
    und = s["output/lessons-misc/a.md#2"]
    assert (und["state"], und["due"]) == ("to_nick", True)


def test_due_jsonl_records_are_the_undisposed_rows_the_launch_gate_reads(tmp_path, mem):
    """Cross-tool parity: a due jsonl record is a row swarm_lessons_write.undisposed lists,
    and an undisposed row that is not due is one the automatic drain will dispose."""
    import swarm_lessons_write as sw
    repo = _synthetic_tree(tmp_path, mem)
    und = {f"output/lessons-{u['swarm']}/lessons.jsonl:{u['line']}" for u in sw.undisposed(repo)}
    recs = [r for r in ll.read_swarm_lessons(repo, mem) if "lessons.jsonl" in r["ref"]]
    for r in recs:
        if r["due"] and not r["reason"].startswith("row defect"):
            assert r["ref"] in und, r
        if r["ref"] in und and not r["due"]:
            assert r["state"] in ("bump", "recorded"), r


def test_the_classifier_is_the_one_the_planner_imports():
    import memory_write as mw
    assert mw.classify_swarm_lessons is ll.classify_swarm_lessons
    assert mw.NOT_A_FIRE_RE is ll.NOT_A_FIRE_RE


def test_an_unknown_state_is_refused_by_the_planner_not_skipped(tmp_path, mem, monkeypatch):
    import memory_write as mw
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **x.** no rule.\n")
    real = ll.read_swarm_lessons

    def bad(*a, **k):
        recs = real(*a, **k)
        recs[0]["state"] = "mystery"
        return recs
    monkeypatch.setattr(mw, "read_swarm_lessons", bad)
    with pytest.raises(ValueError):
        mw.plan_lesson_bumps(repo, mem)


def test_the_synthetic_tree_lands_each_record_where_the_rules_say(tmp_path, mem):
    repo = _synthetic_tree(tmp_path, mem)
    got = {k: (r["state"], r["due"]) for k, r in states(repo, mem).items()}
    assert got == {
        "output/lessons-1128/a.md#1": ("bump", False),
        "output/lessons-1128/a.md#2": ("recorded", False),
        "output/lessons-1128/a.md#3": ("to_nick", False),
        "output/lessons-1128/a.md#4": ("to_nick", False),
        "output/lessons-1128/a.md#5": ("to_nick", False),
        "output/lessons-1128/a.md#6": ("to_nick", False),
        "output/lessons-misc/a.md#1": ("to_nick", True),
        "output/lessons-misc/a.md#2": ("to_nick", True),
        "output/lessons-1129b/b.md#1": ("recorded", False),
        "output/lessons-1202/c.md#1": ("to_nick", True),
        "output/lessons-1202/lessons.jsonl:1": ("to_nick", True),
        "output/lessons-1202/lessons.jsonl:2": ("to_nick", True),
        "output/lessons-1202/lessons.jsonl:3": ("bump", False),
        "output/lessons-1202/lessons.jsonl:4": ("dropped", False),
        "output/lessons-1202/lessons.jsonl:5": ("disposed", False),
        "output/lessons-1202/lessons.jsonl:6": ("to_nick", True),
    }


def test_the_planner_buckets_every_record_once_and_agrees_with_the_ledger(tmp_path, mem):
    import memory_write as mw
    repo = _synthetic_tree(tmp_path, mem)
    plan = mw.plan_lesson_bumps(repo, mem)
    refs = [x["ref"] for k in mw.PLAN_BUCKETS for x in plan[k]]
    assert len(refs) == len(set(refs)) == 16
    by_state = {r["ref"]: r["state"] for r in ll.read_swarm_lessons(repo, mem)}
    for bucket, state in mw.PLAN_BUCKETS.items():
        assert all(by_state[x["ref"]] == state for x in plan[bucket]), bucket


def _live():
    from hook_runtime import claude_project_dir
    from vault_paths import main_checkout
    root = main_checkout(REPO)
    return root, claude_project_dir(root) / "memory"


def test_live_ledger_and_planner_agree_row_for_row():
    """Real data, read-only: the ledger's states and the planner's buckets, row for row."""
    import memory_write as mw
    root, mem = _live()
    if not mem.is_dir() or not any((root / "output").glob("lessons-*")):
        pytest.skip("no live memory tier or swarm lessons from here")
    recs = ll.read_swarm_lessons(root, mem)
    plan = mw.plan_lesson_bumps(root, mem)
    planned = {x["ref"]: state for b, state in mw.PLAN_BUCKETS.items() for x in plan[b]}
    assert len(planned) == len(recs)
    assert planned == {r["ref"]: r["state"] for r in recs}


def test_a_new_rule_disposition_whose_file_does_not_exist_is_to_nick(tmp_path, mem):
    """retro-1204's writer refuses a new-rule disposition until the rule file exists; a row sealed
    before that check is not counted as disposed (coordinator note, 2026-12-04)."""
    repo = tmp_path / "repo"
    jsonl(repo, "1203", [row("1203", "A new rule nobody wrote yet.",
                             disposition=("new-rule", "feedback_never_written.md")),
                         row("1203", "A new rule somebody wrote.",
                             disposition=("new-rule", "feedback_written.md"))])
    rule(mem, "feedback_written.md")
    s = states(repo, mem)
    gone = s["output/lessons-1203/lessons.jsonl:1"]
    assert (gone["state"], gone["due"]) == ("to_nick", True)
    assert "feedback_never_written.md" in gone["reason"]
    assert s["output/lessons-1203/lessons.jsonl:2"]["state"] == "disposed"


def test_the_standup_template_line_prints_the_keys_the_ledger_emits(tmp_path, mem):
    """Q97 check 6: /standup shows the swarm-lessons due count, read from the keys --summary
    actually carries (a template naming a key the tool does not emit prints nothing)."""
    skill = (REPO / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    line = next(l for l in skill.splitlines() if l.startswith("Learning lanes: [due_total]"))
    assert "[lanes.swarm-lessons.due]" in line and "[lanes.swarm-lessons.open_pre_cutoff]" in line
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Old.** no rule.\n")
    lane = ll.collect(repo, mem)["lanes"]["swarm-lessons"]
    assert {"due", "open_pre_cutoff"} <= set(lane)


def test_a_present_empty_swarm_lessons_lane_still_carries_the_standup_keys(tmp_path, mem):
    repo = tmp_path / "repo"
    (repo / "output" / "lessons-1202").mkdir(parents=True)
    lane = ll.collect(repo, mem)["lanes"]["swarm-lessons"]
    assert (lane["due"], lane["open_pre_cutoff"], lane["states"]) == (0, 0, {})


# --- review round 1 (Codex F1, Grok F1-F3), 2026-12-04 ---

def test_r1_a_symlinked_rule_is_never_proposed(tmp_path, mem):
    real = rule(tmp_path, "feedback_real.md", occ="1", reopen_at="3")
    (mem / "feedback_link.md").symlink_to(real)
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Fire.** feedback_link.md fired.\n")
    r = states(repo, mem)["output/lessons-1128/a.md#1"]
    assert r["state"] == "to_nick" and "symlink" in r["reason"]


def test_r1_symlink_refusal_agrees_with_record_fire(tmp_path, mem, monkeypatch):
    import memory_frontmatter as mf
    real = rule(tmp_path, "feedback_real.md", occ="1", reopen_at="3")
    link = mem / "feedback_link.md"
    link.symlink_to(real)
    assert ll.fire_refusal(link)
    monkeypatch.setenv("CLAUDECODE", "1")
    with pytest.raises(mf.WriteRefused):
        mf.record_fire(link, "2026-12-04: a fixture fire")


def test_r1_a_long_lesson_that_says_do_not_bump_past_400_chars_is_not_a_bump(tmp_path, mem):
    rule(mem, "feedback_ok.md", occ="1", reopen_at="3")
    repo = tmp_path / "repo"
    long = "x" * 450
    md(repo, "lessons-1128", "a.md",
       f"Last updated: 2026-11-28\n\n1. **Fire.** feedback_ok.md {long} do not bump.\n")
    jsonl(repo, "1202", [row("1202", f"feedback_ok.md seen. {long} Do not bump.", "feedback_ok.md")])
    s = states(repo, mem)
    assert s["output/lessons-1128/a.md#1"]["state"] == "to_nick"
    assert s["output/lessons-1202/lessons.jsonl:1"]["state"] == "to_nick"


def test_r1_an_unbacked_bump_disposition_is_to_nick_not_disposed(tmp_path, mem):
    """A bump disposition sealed before the writer checked evidence (2229.F1): the rule body does
    not cite the lesson, so it is not counted closed. A backed one stays disposed."""
    rule(mem, "feedback_ok.md", occ="1", reopen_at="3")
    p = rule(mem, "feedback_cited.md", occ="2", reopen_at="3")
    p.write_text(p.read_text(encoding="utf-8") + "\nFire: output/lessons-1202/lessons.jsonl:2\n",
                 encoding="utf-8")
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "A fire disposed as bump, never counted.", "feedback_ok.md",
                             disposition=("bump", "feedback_ok.md")),
                         row("1202", "A fire disposed as bump, counted.", "feedback_cited.md",
                             disposition=("bump", "feedback_cited.md"))])
    s = states(repo, mem)
    a = s["output/lessons-1202/lessons.jsonl:1"]
    assert (a["state"], a["due"]) == ("to_nick", True) and "does not record a fire" in a["reason"]
    assert s["output/lessons-1202/lessons.jsonl:2"]["state"] == "disposed"


# --- review round 2 (Codex F1, Grok F1), 2026-12-04: swarm_date year wrap ---

@pytest.mark.parametrize("swarm,at,want", [
    ("1202", "2026-11-30T00:00:00+00:00", "2026-12-02"),   # a row dated before its swarm id
    ("1202", "2026-11-28", "2026-12-02"),
    ("1231", "2027-01-02", "2026-12-31"),                  # the wrap the old rule existed for
    ("0101", "2026-12-31", "2027-01-01"),
    ("1202", "2026-12-04", "2026-12-02"),
    ("0229", "2028-03-01", "2028-02-29"),
    ("0229", "2026-03-01", ""),                             # no Feb 29 near this row
    ("1302", "2026-12-04", ""),
])
def test_r2_swarm_date_picks_the_nearest_year(swarm, at, want):
    assert ll.swarm_date(swarm, at) == want


def test_r2_a_new_swarm_row_dated_before_its_swarm_is_still_due(tmp_path, mem):
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "Written early for swarm 1202.", at="2026-11-30T00:00:00+00:00")])
    md(repo, "lessons-1202", "a.md", "Last updated: 2026-11-28\n\n1. **Early.** no rule named.\n")
    s = states(repo, mem)
    assert s["output/lessons-1202/lessons.jsonl:1"]["due"] is True
    assert s["output/lessons-1202/a.md#1"]["due"] is True
    import swarm_lessons_write as sw
    assert [u["line"] for u in sw.undisposed(repo)] == [1]   # the launch gate agrees


def test_r2_a_duplicate_same_swarm_row_disposes_after_the_first_bump(tmp_path, mem):
    """Codex r2 F2 did not reproduce: after the first bump the rule body names the swarm folder,
    lesson_cited accepts it, and the second row's bump disposition is written."""
    import subprocess
    rule(mem, "feedback_ok.md", occ="1", reopen_at="5")
    repo = tmp_path / "repo"
    jsonl(repo, "1202", [row("1202", "First fire of the ok rule here.", "feedback_ok.md"),
                         row("1202", "Second fire of the ok rule here.", "feedback_ok.md")])
    p = subprocess.run([sys.executable, str(REPO / "tools" / "memory_write.py"), "--memory-dir",
                        str(mem), "bump-from-lessons", "--repo-root", str(repo)],
                       capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, CLAUDECODE="1", PYTHONIOENCODING="utf-8"))
    out = json.loads(p.stdout)
    assert [b["disposition"] for b in out["bumped"]] == ["disposed"]
    assert [d["disposition"] for d in out["disposed"]] == ["disposed"]
    assert out["refused"] == []



# --- mutation survivors at b4d814e2 (2026-12-04) ---

def test_m_fire_refusal_returns_an_empty_list_when_the_writer_accepts(mem):
    assert ll.fire_refusal(rule(mem, "feedback_a.md", occ="1", reopen_at="3")) == []


def test_m_a_frontmatter_defect_is_reported_as_the_defect(mem):
    why = ll.fire_refusal(rule(mem, "feedback_a.md", raw="no block here\n"))
    assert len(why) == 1 and why[0].startswith("frontmatter: no_frontmatter")


@pytest.mark.parametrize("shape", ["flow_metadata", "anchor"])
def test_m_a_shape_only_the_re_read_refuses_is_never_proposed(tmp_path, mem, shape):
    raw = {"flow_metadata": '---\nname: feedback_a\nmetadata: {occurrences: 1, reopen_at: 3, '
                            'promoted: "no"}\n---\nb\n',
           "anchor": '---\nname: feedback_a\nmetadata:\n  occurrences: &n 1\n  reopen_at: 3\n'
                     '  last: *n\n  promoted: "no"\n---\nb\n'}[shape]
    rule(mem, "feedback_a.md", raw=raw)
    repo = tmp_path / "repo"
    md(repo, "lessons-1128", "a.md", "Last updated: 2026-11-28\n\n1. **Fire.** feedback_a.md fired.\n")
    r = states(repo, mem)["output/lessons-1128/a.md#1"]
    assert r["state"] == "to_nick" and "re-read" in r["reason"]


@pytest.mark.parametrize("at", ["2026-13-45", "2026-02-30T00:00:00+00:00"])
def test_m_a_row_date_that_is_not_a_calendar_day_has_no_swarm_date(at):
    assert ll.swarm_date("1202", at) == ""


# --- 2446.F1 (Grok r2 P0, coordinator 2026-12-04): every date spelling that reaches swarm_date.
# Callers: learning_ledger.lesson_date (jsonl `at`; markdown `when` from Last updated or the folder
# date; a defect row's folder date), swarm_lessons_write.undisposed via requires_disposition (row
# `at`), launch_swarm.lesson_problems (row `at`; the launch day YYYY-MM-DD or today).

SPELLINGS = {
    "iso_utc": "{d}T22:00:00+00:00",
    "iso_pacific": "{d}T14:00:00-08:00",
    "iso_z": "{d}T22:00:00Z",
    "iso_micro": "{d}T22:00:00.123456+00:00",
    "date_only": "{d}",
}


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
@pytest.mark.parametrize("swarm,row_day,want", [
    ("1202", "2026-11-28", "2026-12-02"),   # row four days before its swarm id (2446.F1)
    ("1202", "2026-11-30", "2026-12-02"),   # two days before (Codex 2442.F1)
    ("1202", "2026-12-01", "2026-12-02"),
    ("1202", "2026-12-09", "2026-12-02"),   # a week after
    ("1231", "2027-01-03", "2026-12-31"),   # across the year, row after
    ("0102", "2026-12-30", "2027-01-02"),   # across the year, row before
    ("1129b", "2026-12-04", "2026-11-29"),  # a letter-suffixed swarm id
])
def test_2446_every_spelling_dates_the_swarm_nearest_its_row(spelling, swarm, row_day, want):
    assert ll.swarm_date(swarm, SPELLINGS[spelling].format(d=row_day)) == want


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
def test_2446_a_no_rule_row_before_its_swarm_is_due_through_every_reader(tmp_path, mem, spelling):
    """jsonl through the ledger and the launch gate's undisposed, for each `at` spelling the
    writer's schema accepts (validate parses `at` with fromisoformat and needs a T)."""
    import swarm_lessons_write as sw
    at = SPELLINGS[spelling].format(d="2026-11-28")
    repo = tmp_path / "repo"
    r = row("1202", "Written before its swarm id, no rule.", at=at)
    jsonl(repo, "1202", [r])
    rec = states(repo, mem)["output/lessons-1202/lessons.jsonl:1"]
    if sw.validate(r):   # a spelling the writer rejects is a defect row: still due, by folder
        assert rec["reason"].startswith("row defect")
    assert (rec["state"], rec["due"]) == ("to_nick", True)
    assert ll.requires_disposition("1202", at) is True


@pytest.mark.parametrize("text,folder", [
    ("Last updated: 2026-11-28\n\n1. **x.** no rule.\n", "lessons-1202"),   # Last updated
    ("# no date line\n\n1. **x.** no rule.\n", "lessons-1202"),             # folder date
    ("Last updated: 2026-11-28\n\n1. **x.** no rule.\n", "lessons-1202b"),  # suffixed folder
])
def test_2446_markdown_spellings_are_due(tmp_path, mem, text, folder):
    repo = tmp_path / "repo"
    md(repo, folder, "a.md", text)
    rec = states(repo, mem)[f"output/{folder}/a.md#1"]
    assert (rec["state"], rec["due"]) == ("to_nick", True)


def test_2446_a_defect_row_in_a_new_folder_is_due_by_its_folder_date(tmp_path, mem):
    repo = tmp_path / "repo"
    f = repo / "output" / "lessons-1202" / "lessons.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text("{not json\n", encoding="utf-8")
    rec = states(repo, mem)["output/lessons-1202/lessons.jsonl:1"]
    assert rec["at"].endswith("-12-02") and rec["due"] is True


@pytest.mark.parametrize("launch_day", ["2026-12-04", "2026-11-30"])
def test_2446_the_launch_gate_dates_a_folder_against_its_launch_day(launch_day):
    """launch_swarm dates an unreadable row's folder against the launch day (date_only)."""
    assert ll.swarm_date("1202", launch_day) == "2026-12-02"
