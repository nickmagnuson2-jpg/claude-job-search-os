"""The row of an outside check: what swarm_retro.py outside-check writes and refuses, which rows
count, and what a missing one stops (the next launch through the plan review, and the landing).
The fixture is the plan review's small repo; every value is synthetic."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import test_swarm_retro_plan_review as tp
from test_swarm_retro_plan_review import (BRIEF, KEY, REVIEWER, SID, STEM, _fill, _git, _probs,  # noqa: F401
                                          repo, sr, swarm_events)
import land_branch  # noqa: E402,F401  (it registers the pushed kind)

BUILDER = "cccccccc-1111-4222-8333-444455556666"
SUCCESSOR = "dddddddd-1111-4222-8333-444455556666"
LINE = "- **Outside check:** reader `Codex` against `data/workstreams/w.md`; pass: agrees\n"
WITH_LINE = BRIEF.replace("- **Done when:** the branch is READY\n", "- **Done when:** the branch is READY\n" + LINE)
assert WITH_LINE != BRIEF


def launch(root, section="S1", branch="x1", session=BUILDER, brief=WITH_LINE, stem=STEM, name="copy.md"):
    copy = root / "output" / f"swarm-{STEM}" / "prompts" / name
    copy.parent.mkdir(exist_ok=True)
    copy.write_text(brief)
    swarm_events.append(root, "launch", stem=stem, section=section, session=session, prompt_sha="x",
                        source="launch", branch=branch, prompt_path="p", rulings=[], opened=True,
                        brief_path=str(copy.relative_to(root)))


@pytest.fixture
def built(repo):
    """S1 launched with the line; its branch x1 has a commit of its own."""
    tp._git(repo, "checkout", "-q", "-b", "x1")
    change(repo, "one")
    launch(repo)
    return repo


def change(root, text, branch="x1"):
    tp._git(root, "checkout", "-q", branch)
    (root / "code.txt").write_text(text)
    tp._git(root, "add", "code.txt")
    tp._git(root, "commit", "-q", "-m", text)
    tp._git(root, "checkout", "-q", "main")


def record(root, monkeypatch, capsys, section="S1", result="pass", out="output/check.txt", text="agrees",
           branch="x1", reviewer=REVIEWER, line="I ran it and it agrees", swarm=SID):
    if text is not None:
        (root / out).write_text(text)
    f = root / "output" / "line.txt"
    f.write_text(line)
    monkeypatch.setenv(swarm_events.SESSION_ENV, reviewer)
    code = sr.main(["outside-check", "--swarm", swarm, "--section", section, "--result", result, "--line-file",
                    str(f), "--output", out, "--root", str(root), *(["--branch", branch] if branch else [])])
    return code, json.loads(capsys.readouterr().out)


def tree(root, ref="x1"):
    return tp._git(root, "rev-parse", f"{ref}^{{tree}}")


def missing(root):
    return [p for p in _probs(root) if "outside check" in p]


def landing(root, branch="x1"):
    return sr.outside_landing(root, branch, tp._git(root, "rev-parse", branch))


def test_plan_review_refuses_a_missing_outside_check_row(built):
    _fill(built)
    assert missing(built) == ["plan review: S1: outside check: no row for branch x1 at its tip's tree"]
    assert landing(built)[0] == ["S1: outside check: no row for branch x1 at its tip's tree"]


def test_a_recorded_pass_counts_at_the_review_and_the_landing(built, monkeypatch, capsys):
    code, out = record(built, monkeypatch, capsys)
    assert code == 0 and out["status"] == "ok"
    [row] = swarm_events.read(built, "outside_check")
    assert (row["stem"], row["section"], row["branch"], row["checked_tree"], row["reviewer"], row["output"]) == \
        (STEM, "S1", "x1", tree(built), REVIEWER, "output/check.txt")
    assert row["line"] == "I ran it and it agrees"
    _fill(built)
    assert missing(built) == [] and landing(built) == ([], None)


@pytest.mark.parametrize("kw, needle", [
    ({"out": "output/gone.txt", "text": None}, "missing or empty"),
    ({"text": ""}, "missing or empty"),
    ({"text": " \n"}, "missing or empty"),
    ({"out": "../out.txt"}, "outside the repo"),
    ({"reviewer": BUILDER}, "built the section"),
    ({"reviewer": BUILDER.upper()}, "built the section"),
    ({"reviewer": SUCCESSOR}, "built the section"),
    ({"reviewer": ""}, "no session id"),
    ({"line": " \n"}, "line is empty"),
    ({"section": "S9"}, "launched no section S9"),
    ({"section": "S2"}, "launched no section S2"),
    ({"branch": None}, "--branch"),
    ({"branch": "x2"}, "--branch"),
    ({"swarm": "0101"}, "no swarm"),
], ids=str)
def test_the_writer_refuses(built, monkeypatch, capsys, kw, needle):
    for name, session in ((f"{STEM}-S1b", SUCCESSOR), (f"{STEM}-S11", REVIEWER), ("org", REVIEWER)):
        swarm_events.append(built, "opening", stem=STEM, outgoing="x", successor=name, session=session,
                            prompt_sha="x", prompt_path="p", result="open", waited_s=1)
    code, out = record(built, monkeypatch, capsys, **kw)
    assert code == 2 and needle in out["message"]
    assert swarm_events.read(built, "outside_check") == []


def test_a_branch_that_does_not_exist_is_refused_by_the_writer(repo, monkeypatch, capsys):
    launch(repo)
    code, out = record(repo, monkeypatch, capsys)
    assert code == 2 and "x1 does not exist" in out["message"]


@pytest.mark.parametrize("second, needle", [
    ({"out": "output/check.txt", "text": "new text"}, "path"),
    ({"out": "output/check2.txt", "text": "agrees"}, "checksum"),
    ({"out": "output/../output/check.txt", "text": "new text"}, "path"),
])
@pytest.mark.parametrize("section", ["S1", "S2"])
def test_an_output_of_an_earlier_row_does_not_count_again(built, monkeypatch, capsys, second, needle, section):
    launch(built, "S2", "x2", brief=WITH_LINE)
    tp._git(built, "branch", "x2")
    assert record(built, monkeypatch, capsys)[0] == 0
    code, out = record(built, monkeypatch, capsys, section=section, branch={"S1": "x1", "S2": "x2"}[section], **second)
    assert code == 2 and needle in out["message"] and "earlier" in out["message"]


def _edit(root):
    (root / "output" / "check.txt").write_text("changed later")


@pytest.mark.parametrize("change_it, needle", [
    (_edit, "another checksum"),
    (lambda root: (root / "output" / "check.txt").unlink(), "missing or empty"),
    (lambda root: change(root, "two"), "no row for branch x1 at its tip's tree"),
    (lambda root: _hand_row(root, reviewer=BUILDER), "built the section"),
    (lambda root: _hand_row(root, output="output/check.txt"), "earlier"),
    (lambda root: _hand_row(root, result="fail"), "the check failed"),
])
def test_a_row_stops_counting(built, monkeypatch, capsys, change_it, needle):
    assert record(built, monkeypatch, capsys)[0] == 0
    change_it(built)
    _fill(built)
    [p] = missing(built)
    assert needle in p
    [q] = landing(built)[0]
    assert needle in q


def _hand_row(root, **over):
    """A row the writer would refuse, appended past it: the readers check it again."""
    out = root / over.pop("output", "output/hand.txt")
    out.write_text(f"by hand {over}")
    row = {"stem": STEM, "section": "S1", "result": "pass", "line": "x", "reviewer": REVIEWER,
           "output": str(out.relative_to(root)), "sha256": sr._sha256(out), "branch": "x1",
           "checked_tree": tree(root), **over}
    swarm_events.append(root, "outside_check", **row)


def test_a_new_check_after_a_failed_one_counts(built, monkeypatch, capsys):
    assert record(built, monkeypatch, capsys, result="fail")[0] == 0
    assert "the check failed" in landing(built)[0][0]
    assert record(built, monkeypatch, capsys, out="output/b.txt", text="agrees now")[0] == 0
    assert landing(built)[0] == []


def test_a_landed_branch_is_checked_at_the_tip_that_landed(built, monkeypatch, capsys):
    assert record(built, monkeypatch, capsys)[0] == 0
    tip = tp._git(built, "rev-parse", "x1")
    swarm_events.append(built, "pushed", base="b", tip="t", branches=[{"branch": "x1", "tip": tip}])
    change(built, "later work")
    _fill(built)
    assert missing(built) == []


def mark(root, verdict):
    rows = _fill(root)
    i = next(n for n, r in enumerate(rows) if r["id"] == "S1.done_when")
    rows[i].update(verdict=verdict, follow_up=[tp.NEXT])
    tp._save(root, rows)


def save_retro(root):
    (root / "output" / f"swarm-{STEM}" / "RETRO.md").write_text(tp._retro(root))


def test_a_section_marked_not_met_and_not_on_main_owes_no_row_and_is_named(built):
    mark(built, "NOT MET")
    assert sr.outside_exempt(built) == []          # no retro, nothing is exempt
    save_retro(built)
    assert missing(built) == []
    [note] = sr.outside_exempt(built)
    assert note.startswith(f"swarm {SID} S1 has no outside check")
    assert landing(built)[0]                       # the landing still needs it


def _pushed(root):
    swarm_events.append(root, "pushed", base="b", tip="t",
                        branches=[{"branch": "x1", "tip": tp._git(root, "rev-parse", "x1")}])


@pytest.mark.parametrize("on_main", [
    _pushed,
    lambda root: tp._git(root, "merge", "-q", "--no-ff", "-m", "land", "x1"),
    lambda root: launch(root, branch="none"),        # no branch: its records are already changed
], ids=["pushed row", "merged into main", "no branch"])
def test_not_met_alone_does_not_exempt(built, on_main):
    on_main(built)
    mark(built, "NOT MET")
    save_retro(built)
    assert missing(built) and sr.outside_exempt(built) == []


@pytest.mark.parametrize("verdict", ["MET", "PARTLY", "NOT TESTABLE NOW"])
def test_another_verdict_still_owes_the_row(built, verdict):
    mark(built, verdict)
    save_retro(built)
    assert missing(built) and sr.outside_exempt(built) == []


def test_another_sections_not_met_exempts_nothing(built):
    rows = _fill(built)
    for r in rows:
        if r["id"] in ("S2.done_when", "S1.outcome"):
            r.update(verdict="NOT MET", follow_up=[tp.NEXT])
    tp._save(built, rows)
    assert missing(built)


def test_a_swarm_launched_without_the_line_owes_nothing(built, monkeypatch, capsys):
    (built / "output" / "swarm-events.jsonl").unlink()
    launch(built, brief=BRIEF, name="old.md")
    _fill(built)
    assert missing(built) == [] and landing(built) == ([], None)


def test_the_brief_itself_answers_when_the_launched_copy_is_gone(built):
    (built / "output" / f"swarm-{STEM}" / "prompts" / "copy.md").unlink()
    (built / "output" / f"swarm-{STEM}" / "brief.md").write_text(WITH_LINE)
    _fill(built)
    assert missing(built)


def test_a_launch_whose_brief_is_gone_altogether_does_not_break_the_landing(built):
    folder = built / "output" / f"swarm-{STEM}"
    (folder / "prompts" / "copy.md").unlink()
    (folder / "brief.md").unlink(missing_ok=True)
    assert sr._outside_owed(built, sr.parse_stem(STEM)) == {}
    assert landing(built)[0] == []


def test_two_branches_of_a_section_each_need_a_row(built, monkeypatch, capsys):
    tp._git(built, "branch", "x2")
    launch(built, branch="x1 and x2")
    assert record(built, monkeypatch, capsys)[0] == 0
    _fill(built)
    assert missing(built) == ["plan review: S1: outside check: no row for branch x2 at its tip's tree"]


def test_a_branch_of_an_earlier_launch_of_the_section_still_owes_its_row(built, monkeypatch, capsys):
    tp._git(built, "branch", "x2")
    launch(built, branch="x2")                    # S1 launched again, its brief names another branch now
    for branch in ("x1", "x2"):
        assert landing(built, branch)[0] == [f"S1: outside check: no row for branch {branch} at its tip's tree"]
    assert record(built, monkeypatch, capsys)[0] == 0
    assert landing(built, "x1") == ([], None) and landing(built, "x2")[0]


def test_a_later_launch_without_the_line_keeps_the_duty_of_the_earlier_one(built, monkeypatch, capsys):
    launch(built, brief=BRIEF, name="without.md")     # the same section and branch, opened once more
    assert landing(built)[0] == ["S1: outside check: no row for branch x1 at its tip's tree"]
    assert record(built, monkeypatch, capsys)[0] == 0
    assert landing(built) == ([], None)


def test_the_plan_review_asks_only_what_the_newest_launch_of_a_section_names(built):
    launch(built, brief=BRIEF, name="without.md")
    _fill(built)
    assert missing(built) == []


def test_a_section_on_another_branch_asks_nothing_of_this_landing(built, monkeypatch, capsys):
    done = "- **Done when:** the record is on main\n"
    launch(built, section="S2", branch="x2", brief=WITH_LINE.replace(done, done + LINE), name="s2.md")
    assert record(built, monkeypatch, capsys)[0] == 0
    assert landing(built) == ([], None)


def test_the_writer_takes_what_any_launch_of_the_section_named(built, monkeypatch, capsys):
    launch(built, branch="none")
    for n, branch in enumerate(("x1", None)):
        assert record(built, monkeypatch, capsys, branch=branch, out=f"output/{n}.txt", text=str(n))[0] == 0
    code, out = record(built, monkeypatch, capsys, branch="main", out="output/2.txt", text="2")
    assert code == 2 and "S1 builds on x1;" in json.dumps(out)


def test_the_landing_reads_only_the_newest_swarm_that_declares_the_branch(built, monkeypatch, capsys):
    newer = "122426"
    launch(built, stem=newer, brief=BRIEF, name="newer.md")
    assert landing(built) == ([], None)


def test_a_newer_swarm_without_the_branch_does_not_end_the_duty(built):
    launch(built, stem="122426", branch="x2", brief=BRIEF, name="newer.md")
    assert landing(built)[0] == ["S1: outside check: no row for branch x1 at its tip's tree"]


def test_a_branch_no_launch_names_is_noted_not_refused(built):
    probs, note = landing(built, "main")
    assert probs == [] and "main" in note and "no launch" in note


# ------------------------------------------------------------------ a section without a branch
OWNS = WITH_LINE.replace(LINE, LINE + "- **Owns:** `data/workstreams/w.md`, `data/people/`\n")


@pytest.fixture
def records(repo):
    launch(repo, branch="none", brief=OWNS)
    (repo / "data" / "people").mkdir()
    (repo / "data" / "people" / "a.md").write_text("a")
    for f in ("workstreams/w.md", "people/a.md"):
        _touch(repo, f, -3600)
    return repo


def _touch(root, rel, seconds):
    import time
    t = time.time() + seconds
    os.utime(root / "data" / rel, (t, t))


def test_a_section_without_a_branch_needs_a_check_after_its_last_change(records, monkeypatch, capsys):
    window = {"window": "2026-12-23T17:00:00-08:00 to 2099-01-01T00:00:00-08:00"}
    _fill(records)
    bad = lambda **kw: [p for p in _probs(records, **kw) if "outside check" in p]  # noqa: E731
    assert bad(**window) == ["plan review: S1: outside check: no row"]
    assert record(records, monkeypatch, capsys, branch="x1")[0] == 2      # it has none
    assert record(records, monkeypatch, capsys, branch=None)[0] == 0
    assert "checked_tree" not in swarm_events.read(records, "outside_check")[0]
    assert bad(**window) == []
    for rel in ("workstreams/w.md", "people/a.md"):
        _touch(records, rel, 3600)
        [p] = bad(**window)
        assert f"data/{rel} changed after the check" in p
        assert bad(window="not readable")   # no window end, nothing is exempt
        assert bad() == []         # after the window end the change is not the section's
        _touch(records, rel, -3600)


def test_an_owned_file_that_is_gone_does_not_break_the_check(records, monkeypatch, capsys):
    assert record(records, monkeypatch, capsys, branch=None)[0] == 0
    (records / "data" / "people" / "a.md").unlink()
    _fill(records)
    assert missing(records) == []


# ------------------------------------------------------------------ where a missing row is seen
def test_land_branch_refuses_a_branch_without_a_row(tmp_path, monkeypatch, capsys):
    import test_land_branch as tl
    r = tl.repo.__wrapped__(tmp_path, monkeypatch) if hasattr(tl.repo, "__wrapped__") else None
    assert r, "the landing fixture could not be built"
    tl.branch(r, "feat", {"f.py": "x = 1\n"})
    check = lambda: tl.by_name(land_branch.check(r["root"], ["feat"], gh=tl.gh_local_main(r)))["feat"]  # noqa: E731
    refused = lambda x: [p for p in x["refusals"] if "outside check" in p]  # noqa: E731
    first = check()
    assert refused(first) == [] and "notes" not in first     # no launch record at all
    (r["root"] / "output" / f"swarm-{STEM}").mkdir(parents=True)
    launch(r["root"], branch="other")
    assert refused(check()) == [] and any("no launch row names feat" in n for n in check()["notes"])
    launch(r["root"], branch="feat")
    x = check()
    assert refused(x) == ["S1: outside check: no row for branch feat at its tip's tree"]
    assert x["ready"] is False and x["steps"]["outside_check"]["ok"] is False
    assert record(r["root"], monkeypatch, capsys, branch="feat")[0] == 0
    assert refused(check()) == [] and check()["ready"] is True


def test_the_launcher_prints_each_exempt_section(tmp_path, monkeypatch, capsys):
    import test_launch_swarm as tls
    d = tmp_path / "output" / "overnight-010126"
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    (tmp_path / "data" / "workstreams").mkdir(parents=True)
    (tmp_path / "data" / "workstreams" / "filled.md").write_text("# filled\n")
    monkeypatch.setattr(tls.ls, "retro_problems", lambda brief, root: [])
    monkeypatch.setattr(sr, "outside_exempt", lambda root: [f"S7 is exempt in {root}"])
    p = tls.write_brief(d, tls.filled_template())
    assert tls.ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path), "--dry-run"]) == 0
    assert f"NOTE: S7 is exempt in {tmp_path}" in capsys.readouterr().err
