"""The outside check (rulings Q392, Q393): a section that builds code or changes records names who
checks its result from outside. Here: which section needs the line, what the line must say, and
what a reopened swarm owes. Every fixture is synthetic."""
from __future__ import annotations

import re

import pytest

import test_launch_swarm as tls
from test_launch_swarm import (OUTSIDE_LINE, _reopen, filled_template, ls, no_retro_state,  # noqa: F401
                               run_dir, tmp_ledger, write_brief)


def with_line(line: str | None, **fields) -> str:
    """The filled template with this Outside check line (None: no line) and these fields."""
    t = filled_template().replace(OUTSIDE_LINE + "\n", f"{line}\n" if line else "")
    for name, value in fields.items():
        t, n = re.subn(rf"^- \*\*{name.replace('_', ' ')}:\*\* .*$", lambda m: f"- **{name.replace('_', ' ')}:** {value}",
                       t, flags=re.M)
        assert n == 1, name
    return t


def outside(run_dir, text: str) -> list:
    return [p for p in ls.brief_check(write_brief(run_dir, text), org="proj-org") if "Outside check" in p]


def line(kind="run", who="python3 tools/probe.py", against="data/workstreams/filled.md", passes="3 rows") -> str:
    return (f"- **Outside check:** {kind} `{who}`" + (f" against `{against}`" if against else "")
            + f"; pass: {passes}".rstrip())


def test_brief_check_refuses_a_section_without_outside_check(run_dir):
    problems = outside(run_dir, with_line(None))
    assert len(problems) == 1 and problems[0].startswith("S1: no '- **Outside check:**' line")


EXEMPT = {"Branch": "none", "Owns": "`output/research/page.md`", "Writer": "n/a: no state written"}


@pytest.mark.parametrize("change, needed", [
    ({}, False),
    ({"Branch": "none; reads only"}, False),
    ({"Owns": "`output/research/`, output/research/b.md"}, False),
    ({"Owns": "`output/`"}, False),
    ({"Branch": "events-x"}, True),                                    # a tracked file, Writer none (L1)
    ({"Writer": "workstream_write.py"}, True),                         # records, no branch (L4)
    ({"Owns": "`output/research/page.md`, tools/x.py"}, True),
    ({"Owns": "`output/research/page.md`, their tests under tests/scripts/"}, True),
    ({"Owns": "`output/../tools/x.py`"}, True),
    ({"Owns": "the page"}, True),                                      # unreadable: in doubt it is needed
    ({"Owns": "`outputs/page.md`"}, True),
    ({"Branch": "nonesuch"}, True),
], ids=str)
@pytest.mark.parametrize("given", [None, "- **Outside check:** none", "- **Outside check:**"])
def test_which_section_needs_the_line(change, needed, given):
    s = ls.parse_brief(with_line(given, **{**EXEMPT, **change})).sections[0]
    assert bool(ls.outside_check_problems(s, tls.ROOT, tls.ROOT)) is needed


@pytest.mark.parametrize("text, needle", [
    (OUTSIDE_LINE + "\n" + OUTSIDE_LINE, "more than one"),
    (line(kind="self"), "form"),
    (line(kind="runs"), "form"),
    (line(passes=""), "form"),
    (line().split("; pass")[0], "form"),
    (line(against=None), "names no input"),
    (line(kind="reader", who="Codex", against=None), "names no input"),
    (line(against="data/workstreams/gone.md"), "does not exist"),
    (line(kind="reader", who="Codex", against="data/*/gone.md"), "does not exist"),
    (line(against="output/overnight-010126/NEEDS-OWNER.md"), "own folder"),
    (line(against="data/../output/overnight-010126"), "own folder"),
    (line(who="grep -c x data/a.md"), "Baseline command"),
    (line(who="grep  -c x data/a.md"), "Baseline command"),
    (line(who="python3 -m pytest -q"), "runs tests"),
    (line(who="python3 tests/scripts/test_x.py"), "runs tests"),
    (line(who="python3 ./tests/x.py"), "runs tests"),
    (line(who="python3 tools/suite_record.py run"), "runs tests"),
    (line(kind="owner", who="the export", against=None), "not on the Needs owner line"),
    (line(kind="owner", who="Q7", against=None), "not on the Needs owner line"),
    (line(kind="owner", who="Q77"), "takes no against"),
    ("```\n" + OUTSIDE_LINE + "\n```", "no '- **Outside check:**' line"),
])
def test_a_line_that_does_not_count_is_refused(run_dir, text, needle):
    problems = outside(run_dir, with_line(text, Baseline="`grep -c x data/a.md` = 3 (run 2026-01-01)",
                                          Needs_owner="row Q77 of NEEDS-OWNER.md"))
    assert len(problems) == 1 and needle in problems[0]


@pytest.mark.parametrize("owns", ["`data/workstreams/filled.md`", "`data/workstreams/`", "data/workstreams/",
                                  "data/workstreams", "`data/*/filled.md`", "data/workstreams/*.md"])
def test_an_input_the_section_owns_is_refused(run_dir, owns):
    problems = outside(run_dir, with_line(OUTSIDE_LINE, Owns=owns))
    assert len(problems) == 1 and "own Owns line" in problems[0]


@pytest.mark.parametrize("text", [
    line(),
    line(kind="reader", who="Codex, a fresh session"),
    line(kind="reader", who="Codex, which runs pytest itself"),   # only a run may not be tests
    line(against="data/workstreams/filled.md:12"),
    line(against="data/workstreams"),
    line(against="data/*/filled.md"),
    line(kind="owner", who="Q77", against=None),
    line(who="python3 tools/latests.py attests/x"),     # neither is the tests folder
])
def test_a_line_that_counts_passes(run_dir, text):
    assert outside(run_dir, with_line(text, Needs_owner="row Q77 of NEEDS-OWNER.md",
                                      Owns="`data/workstreams/filled.md.bak`")) == []


def test_the_input_is_looked_up_in_the_main_checkout(tmp_path):
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (main / "data").mkdir()
    (main / "data" / "a.md").write_text("x")
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
    s = ls.parse_brief(with_line(line(against="data/a.md"))).sections[0]
    assert ls.outside_check_problems(s, wt, wt / "output") == []


def test_a_reopen_of_a_swarm_launched_before_the_check_is_not_asked(tmp_path):
    old = with_line(None)
    assert ls.brief_check(_reopen(tmp_path, old, old), org="proj-org") == []


def _before(text: str) -> str:
    """The text without its rule 20, as every brief was before the outside check."""
    out, n = re.subn(r"^20\. .*\n", "", text, flags=re.M)
    assert n == 1
    return out


def test_a_swarm_launched_with_19_rules_opens_reopens_and_lands(tmp_path, monkeypatch, capsys):
    import swarm_retro
    old = _before(with_line(None))
    head, s1 = old.split("### S1: ", 1)
    s1, rest = s1.split("\n## ", 1)
    s2 = s1.replace("events-x", "events-y")
    s2 = re.sub(r"^- \*\*Owns:\*\* .*$", "- **Owns:** `tools/second.py`", s2, flags=re.M)
    now = f"{head}### S1: {s1}\n### S2: {s2}\n## {rest}"          # S2 is new since the first launch
    p = _reopen(tmp_path, old, now)
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(ls, "pause", lambda s: None)
    opened = []
    monkeypatch.setattr(ls, "open_window", opened.append)
    for section in ("S2", "S1"):
        code = ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path), section])
        assert code == 0, capsys.readouterr().err
    assert len(opened) == 2
    monkeypatch.setattr(swarm_retro, "_tree", lambda root, tip: "t" * 40)
    for branch in ("events-x", "events-y"):
        assert swarm_retro.outside_landing(tmp_path, branch, "tip") == ([], None)


def test_a_swarm_not_launched_yet_needs_rule_20(run_dir):
    p = write_brief(run_dir, _before(filled_template()))
    assert ls.brief_check(p, org="proj-org") == ["rule 20 is missing under '## Rules for every session'"]


def test_a_swarm_launched_with_rule_20_keeps_it(tmp_path):
    p = _reopen(tmp_path, filled_template(), _before(filled_template()))
    assert ls.brief_check(p, org="proj-org") == ["rule 20 is missing under '## Rules for every session'"]


def test_a_reopen_of_a_swarm_launched_with_the_line_still_needs_it(tmp_path):
    p = _reopen(tmp_path, filled_template(), with_line(None))
    assert any("no '- **Outside check:**' line" in x for x in ls.brief_check(p, org="proj-org"))


def test_an_exempt_section_without_the_line_does_not_mark_an_old_swarm(tmp_path):
    p = _reopen(tmp_path, with_line(None, **EXEMPT), with_line(None))
    assert any("no '- **Outside check:**' line" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_failing_past_retro_refuses_the_launch_but_not_the_text(run_dir, monkeypatch, capsys):
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: ["swarm 010125 has no passing retro"])
    p = write_brief(run_dir, filled_template())
    assert ls.brief_text_check(p, org="proj-org") == []
    assert ls.brief_check(p, org="proj-org") == ["swarm 010125 has no passing retro"]
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1]), "--dry-run"]) == 2
    assert "no passing retro" in capsys.readouterr().err
