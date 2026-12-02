"""tools/facts.py: one record per fact, resolve() source-first then date, get exit codes, sweep.

KB pilot builds 1-2 (output/kb-research/112626-KB-S5-vs-S5B-comparison.md section 3).
Every name, employer and title here is a placeholder.
"""
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import facts  # noqa: E402

SCRIPT = REPO / "tools" / "facts.py"

TITLE = ('<!-- fact: role_title.acme | as_of: 2026-10-01 | source: owner "use the full title" '
         '| forms: cv=Chief of Widgets, Gadgets; prose=Chief of Widgets, reporting to the CEO '
         '| rule: full title everywhere | banned: "Widget Intern"; "Engagement Lead" generic '
         '| supersedes: "Widget Boss" until cv 2026-09-01, prose 2026-10-01, source owner -->')


def rec(source="owner \"x\"", as_of="2026-01-01", value="A", key="k"):
    body = f"{key} | as_of: {as_of} | source: {source} | forms: cv={value}"
    return facts.parse_record(body)


# ---------------------------------------------------------------- resolve: the owner's ruling

def test_agent_value_never_beats_owner_value_even_when_newer():
    owner = rec('owner "my words"', "2026-01-01", "Owner Title")
    agent = rec("agent extracted", "2026-11-01", "Agent Title")
    assert facts.resolve([agent, owner]).value() == "Owner Title"
    assert facts.resolve([owner, agent]).value() == "Owner Title"


def test_owner_file_beats_agent_and_owner_words_beat_owner_file():
    words = rec('owner "said"', "2026-01-01", "W")
    copied = rec("owner_file data/reflections/x.md", "2026-06-01", "F")
    agent = rec("agent", "2026-11-01", "G")
    assert facts.resolve([agent, copied]).value() == "F"
    assert facts.resolve([agent, copied, words]).value() == "W"


def test_within_a_rank_the_later_date_wins():
    old = rec('owner "a"', "2026-01-01", "Old")
    new = rec('owner "b"', "2026-02-01", "New")
    assert facts.resolve([old, new]).value() == "New"
    assert facts.resolve([new, old]).value() == "New"


def test_same_rank_same_date_different_values_is_a_conflict():
    a = rec('owner "a"', "2026-01-01", "One")
    b = rec('owner "b"', "2026-01-01", "Two")
    with pytest.raises(facts.Conflict):
        facts.resolve([a, b])
    assert facts.resolve([a, rec('owner "c"', "2026-01-01", "One")]).value() == "One"


def test_resolve_of_nothing_is_none():
    assert facts.resolve([]) is None


# ---------------------------------------------------------------- parsing

def test_full_record_parses_with_semicolons_inside_a_form():
    [r], errs = facts.scan_text(f"- **Role:** x\n  {TITLE}\n", "data/projects/acme.md")
    assert errs == []
    assert r.key == "role_title.acme" and r.line == 2
    assert r.forms == {"cv": "Chief of Widgets, Gadgets",
                       "prose": "Chief of Widgets, reporting to the CEO"}
    assert r.source_kind == "owner" and r.source_detail == "use the full title"
    assert r.banned == [("Widget Intern", False), ("Engagement Lead", True)]
    [s] = r.supersedes
    assert s.text == "Widget Boss" and s.source == "owner"
    assert s.until == {"cv": date(2026, 9, 1), "prose": date(2026, 10, 1)}


def test_a_form_value_may_carry_its_own_semicolon():
    r = facts.parse_record("k | as_of: 2026-01-01 | source: agent | "
                           "forms: cv=Lead (2018); Analyst (2017); spoken=lead")
    assert r.forms == {"cv": "Lead (2018); Analyst (2017)", "spoken": "lead"}


@pytest.mark.parametrize("body,why", [
    ("k | as_of: 2026-1-01 | source: agent | forms: cv=A", "not YYYY-MM-DD"),
    ("k | as_of: 2026-13-01 | source: agent | forms: cv=A", "month"),
    ("k | as_of: 2026-01-01 | source: owner | forms: cv=A", "quotes"),
    ("k | as_of: 2026-01-01 | source: owner \"\" | forms: cv=A", "quotes"),
    ("k | as_of: 2026-01-01 | source: owner_file | forms: cv=A", "path"),
    ("k | as_of: 2026-01-01 | source: someone | forms: cv=A", "owner, owner_file or agent"),
    ("k | as_of: 2026-01-01 | source: agent | forms: A", "audience=value"),
    ("k | as_of: 2026-01-01 | source: agent", "no forms"),
    ("k | source: agent | forms: cv=A", "no as_of"),
    ("k | as_of: 2026-01-01 | forms: cv=A", "no source"),
    ("k | as_of: 2026-01-01 | source: agent | forms: cv=A | colour: red", "unknown part"),
    ("k | as_of: 2026-01-01 | as_of: 2026-01-02 | source: agent | forms: cv=A", "twice"),
    ("two words | as_of: 2026-01-01 | source: agent | forms: cv=A", "bad key"),
    ("k | as_of: 2026-01-01 | source: agent | forms: cv=A | banned: Intern", "quoted"),
    ("k | as_of: 2026-01-01 | source: agent | forms: cv=A | supersedes: \"X\"", "until"),
    ("k | as_of: 2026-01-01 | source: agent | forms: cv=A | supersedes: \"X\" until soon",
     "YYYY-MM-DD"),
    ("k | as_of: 2026-01-01 | source: agent | forms: cv=A | supersedes: \"X\" until "
     "2026-01-01, source boss", "unknown source"),
])
def test_malformed_records_are_refused(body, why):
    with pytest.raises(facts.Malformed, match=why):
        facts.parse_record(body)


def test_a_record_that_does_not_close_on_its_line_is_an_error():
    recs, errs = facts.scan_text("<!-- fact: k | as_of: 2026-01-01\n | source: agent -->", "f.md")
    assert recs == [] and len(errs) == 1 and "does not close" in errs[0]


def test_ordinary_comments_are_not_records():
    recs, errs = facts.scan_text("- **Role:** x <!-- CHANGED 2026-10-21 per owner -->", "f.md")
    assert recs == [] and errs == []


# ---------------------------------------------------------------- homes and get

def make_repo(root: Path, record: str = TITLE, owner: str = "Pat Example") -> Path:
    (root / "data/projects").mkdir(parents=True)
    (root / "data/projects/acme.md").write_text(f"# Acme\n\n- **Role:** Chief of Widgets\n  {record}\n")
    (root / "data/profile.md").write_text(f"# Profile\n\n- **Name:** {owner}\n")
    (root / "data/goals.md").write_text("# Goals\n")
    return root


def run(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), *args],
                          capture_output=True, text=True,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def test_get_prints_the_value_for_the_audience_with_exit_0(tmp_path):
    root = make_repo(tmp_path / "repo")
    r = run(root, "get", "role_title.acme", "--audience", "prose")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "Chief of Widgets, reporting to the CEO"


def test_get_json_names_the_home_line(tmp_path):
    root = make_repo(tmp_path / "repo")
    r = run(root, "get", "role_title.acme", "--json")
    assert r.returncode == 0 and '"home": "data/projects/acme.md:4"' in r.stdout


def test_get_unknown_key_exits_3_and_prints_no_value(tmp_path):
    root = make_repo(tmp_path / "repo")
    r = run(root, "get", "role_title.other")
    assert r.returncode == 3 and r.stdout == ""
    assert "NO RECORD" in r.stderr and "not evidence" in r.stderr


def test_get_missing_audience_exits_3(tmp_path):
    root = make_repo(tmp_path / "repo")
    r = run(root, "get", "role_title.acme", "--audience", "spoken")
    assert r.returncode == 3 and r.stdout == ""


def test_get_fails_closed_when_a_home_is_missing(tmp_path):
    root = make_repo(tmp_path / "repo")
    (root / "data/goals.md").unlink()
    r = run(root, "get", "role_title.acme")
    assert r.returncode == 2 and r.stdout == ""


def test_get_fails_closed_when_projects_folder_is_empty(tmp_path):
    root = make_repo(tmp_path / "repo")
    (root / "data/projects/acme.md").unlink()
    assert run(root, "get", "role_title.acme").returncode == 2


def test_get_fails_closed_on_any_malformed_record(tmp_path):
    root = make_repo(tmp_path / "repo")
    with open(root / "data/goals.md", "a") as fh:
        fh.write("<!-- fact: broken | as_of: soon | source: agent | forms: cv=x -->\n")
    r = run(root, "get", "role_title.acme")
    assert r.returncode == 2 and r.stdout == ""


def test_get_refuses_a_conflict(tmp_path):
    root = make_repo(tmp_path / "repo")
    with open(root / "data/profile.md", "a") as fh:
        fh.write('<!-- fact: role_title.acme | as_of: 2026-10-01 | source: owner "other" '
                 '| forms: cv=Different -->\n')
    assert run(root, "get", "role_title.acme").returncode == 2


def test_get_from_a_records_file_ignores_the_homes(tmp_path):
    rf = tmp_path / "records.md"
    rf.write_text(f"list\n\n```\n{TITLE}\n```\n")
    r = run(tmp_path / "nowhere", "--records", str(rf), "get", "role_title.acme", "--audience", "cv")
    assert r.returncode == 0 and r.stdout.strip() == "Chief of Widgets, Gadgets"


def test_validate_exit_codes(tmp_path):
    root = make_repo(tmp_path / "repo")
    assert run(root, "validate").returncode == 0
    with open(root / "data/goals.md", "a") as fh:
        fh.write("<!-- fact: broken | as_of: soon | source: agent | forms: cv=x -->\n")
    assert run(root, "validate").returncode == 1
    (root / "data/goals.md").unlink()
    assert run(root, "validate").returncode == 2


# ---------------------------------------------------------------- judging text

@pytest.fixture
def cur():
    [r], _ = facts.scan_text(TITLE)
    return {r.key: r}


def counted(text, cur, path="output/acme/112026-acme-prep.md", aud="prose",
            as_at=date(2026, 11, 27), owner="Pat Example"):
    return [h for h in facts.judge_text(text, cur, path=path, audience=aud, as_at=as_at,
                                        owner=owner) if h["held"] is None]


def test_banned_form_counts(cur):
    [h] = counted("Pat was the Widget Intern at Acme.", cur)
    assert h["kind"] == "banned" and h["key"] == "role_title.acme"


def test_guardrail_line_is_held(cur):
    assert counted("Never write Widget Intern for this role.", cur) == []


def test_override_needs_a_reason(cur):
    assert counted("Pat, Widget Intern <!-- fact-ok: archived copy -->", cur) == []
    assert len(counted("Pat, Widget Intern <!-- fact-ok:  -->", cur)) == 1


def test_superseded_form_counts_only_after_its_until_date_for_the_audience(cur):
    line = "Pat served as Widget Boss at Acme."
    assert counted(line, cur, aud="prose", as_at=date(2026, 9, 15)) == []
    assert len(counted(line, cur, aud="cv", as_at=date(2026, 9, 15))) == 1
    assert len(counted(line, cur, aud="prose", as_at=date(2026, 10, 2))) == 1


def test_generic_form_counts_only_when_anchored_to_the_owner(cur):
    other = "Their Engagement Lead, Sam Other, joined the call."
    assert counted(other, cur) == []
    assert len(counted("Pat Example was an Engagement Lead.", cur)) == 1
    assert len(counted("I was an Engagement Lead there.", cur,
                       path="output/acme/112026-acme-cold-outreach.md")) == 1
    assert counted("I met their Engagement Lead.", cur, path="output/acme/acme.md") == []
    assert len(counted("  - position: Engagement Lead", cur, path="output/cv/x.yaml",
                       aud="cv")) == 1


def test_form_matches_on_word_boundaries_not_inside_words(cur):
    assert counted("Pat was a Widget Interns-only mentor.", cur) == []
    assert len(counted("Pat, widget   intern, Acme", cur)) == 1


# ---------------------------------------------------------------- sweep (build 2)

def make_sweep_repo(tmp_path) -> Path:
    root = make_repo(tmp_path / "repo")
    (root / "data/company-notes").mkdir()
    (root / "data/company-notes/acme.md").write_text("Pat was the Widget Intern.\n")
    (root / "coaching/coached-answers").mkdir(parents=True)
    (root / "coaching/coached-answers/pitch.md").write_text("I was the Widget Intern.\n")
    out = root / "output"
    (out / "acme").mkdir(parents=True)
    (out / "acme/acme.md").write_text("Pat Example, Widget Intern.\n")                 # dossier
    (out / "acme/112026-acme-prep.md").write_text("Pat was Widget Intern.\n")          # prep
    (out / "acme/112026-acme-cover-letter.md").write_text("Fine text.\n")
    (out / "acme/090126-acme-cheat-sheet.md").write_text("Pat, Widget Boss.\n")        # pre-ruling
    (out / "cv").mkdir()
    (out / "cv/112026-example.yaml").write_text("  - position: Widget Intern\n")       # CV
    (out / "analysis").mkdir()
    (out / "analysis/112026-acme-prep.md").write_text("Widget Intern\n")             # excluded
    # The registered copy list the nightly and the CLI sweep read (red team C F2).
    (root / "memory-copy.md").write_text("Pat was Chief of Widgets, Gadgets.\n")
    (out / "facts").mkdir()
    (out / "facts/copies.txt").write_text("# registered copies\nmemory-copy.md\n")
    return root


def test_sweep_lists_a_seeded_hit_in_every_artifact_type(tmp_path):
    root = make_sweep_repo(tmp_path)
    rep = facts.sweep(root, date(2026, 11, 27))
    art = {h["path"] for h in rep["scopes"]["artifacts"]["hits"]}
    assert art == {"output/acme/acme.md", "output/acme/112026-acme-prep.md",
                   "output/cv/112026-example.yaml", "coaching/coached-answers/pitch.md"}
    copies = {h["path"] for h in rep["scopes"]["copies"]["hits"]}
    assert "data/company-notes/acme.md" in copies
    assert rep["drift"] is True


def test_sweep_dates_defects_by_file_but_counts_next_edit_blocks_as_of_today(tmp_path):
    root = make_sweep_repo(tmp_path)
    rep = facts.sweep(root, date(2026, 11, 27))["scopes"]["artifacts"]
    pre = "output/acme/090126-acme-cheat-sheet.md"
    assert pre not in {h["path"] for h in rep["hits"]}          # correct when written
    assert pre in rep["would_block_on_next_edit"]               # but reusing it would block
    assert "output/acme/112026-acme-cover-letter.md" not in rep["would_block_on_next_edit"]


def test_sweep_excludes_output_analysis(tmp_path):
    root = make_sweep_repo(tmp_path)
    rep = facts.sweep(root, date(2026, 11, 27))
    assert not any(h["path"].startswith("output/analysis/")
                   for h in rep["scopes"]["artifacts"]["hits"])


def test_sweep_fails_closed_on_an_empty_artifact_scope(tmp_path):
    root = make_repo(tmp_path / "repo")
    (root / "data/company-notes").mkdir()
    (root / "data/company-notes/acme.md").write_text("ok\n")
    # A registered copy list, so the CLI half reaches the empty-artifact check instead of
    # exiting 2 on a missing output/facts/copies.txt (KB item 8; findings 1640.F4, 1641.F2,
    # 1643.F2: the old assertion passed for that unrelated reason).
    (root / "memory-copy.md").write_text("Pat was Chief of Widgets, Gadgets.\n")
    (root / "output/facts").mkdir(parents=True)
    (root / "output/facts/copies.txt").write_text("# registered copies\nmemory-copy.md\n")
    with pytest.raises(facts.Unreadable, match="artifacts is empty"):
        facts.sweep(root, date(2026, 11, 27))
    r = run(root, "sweep")
    assert r.returncode == 2
    assert "artifacts is empty" in r.stdout + r.stderr, r.stdout + r.stderr
    assert "copies.txt" not in r.stdout + r.stderr


def test_sweep_fails_closed_with_no_records(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "data/projects/acme.md").write_text("# Acme, no record\n")
    with pytest.raises(facts.Unreadable, match="no fact records"):
        facts.sweep(root, date(2026, 11, 27))


def test_sweep_never_reaches_the_sealed_sibling_via_a_symlinked_artifact(tmp_path):
    root = make_sweep_repo(tmp_path)
    sealed = tmp_path / "repo-sealed"
    sealed.mkdir()
    (sealed / "secret-prep.md").write_text("sealed text\n")
    os.symlink(sealed / "secret-prep.md", root / "output/acme/112126-acme-prep.md")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27))


def test_sweep_never_reaches_the_sealed_sibling_via_an_extra_copy(tmp_path):
    root = make_sweep_repo(tmp_path)
    (tmp_path / "repo-sealed").mkdir()
    (tmp_path / "repo-sealed/x.md").write_text("sealed\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(tmp_path / "repo-sealed/x.md")])
    r = run(root, "sweep", "--copy", str(tmp_path / "repo-sealed/x.md"))
    assert r.returncode == 2 and r.stdout == ""


def test_sweep_never_reaches_the_in_repo_sealed_tree(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "data/project-background").mkdir()
    (root / "data/project-background/x.md").write_text("sealed\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=["data/project-background/x.md"])


def test_sweep_cli_exit_1_on_drift_and_0_when_clean(tmp_path):
    root = make_sweep_repo(tmp_path)
    assert run(root, "sweep", "--today", "2026-11-27").returncode == 1
    for p in [root / "data/company-notes/acme.md", root / "coaching/coached-answers/pitch.md",
              root / "output/acme/acme.md", root / "output/acme/112026-acme-prep.md",
              root / "output/cv/112026-example.yaml"]:
        p.write_text("clean\n")
    r = run(root, "sweep", "--today", "2026-11-27")
    assert r.returncode == 0, r.stdout


def test_nightly_never_raises_and_records_drift(tmp_path):
    root = make_repo(tmp_path / "repo")
    rep = facts.nightly(root, date(2026, 11, 27))
    assert rep["drift"] is True and "error" in rep
    rep = facts.nightly(tmp_path / "missing", date(2026, 11, 27))
    assert rep["drift"] is True


def test_file_date_reads_the_mmddyy_prefix(tmp_path):
    p = tmp_path / "090126-x-prep.md"
    p.write_text("x")
    assert facts.file_date(p) == date(2026, 9, 1)


def test_a_form_banned_by_two_records_is_one_hit_per_line():
    a = facts.parse_record('a | as_of: 2026-01-01 | source: owner "x" | forms: cv=A | banned: "Widget Intern"')
    b = facts.parse_record('b | as_of: 2026-01-01 | source: owner "x" | forms: cv=B | banned: "Widget Intern"')
    hits = facts.judge_text("Pat, Widget Intern\nPat, Widget Intern", {"a": a, "b": b},
                            path="output/x/112026-x-prep.md", audience="prose",
                            as_at=date(2026, 11, 27), owner="Pat Example")
    assert [h["line"] for h in hits] == [1, 2]


def test_a_line_naming_a_related_records_current_form_is_documenting_the_fix():
    title = facts.parse_record('role_title.acme | as_of: 2026-01-01 | source: owner "x" | '
                               'forms: cv=Chief of Widgets | banned: "Widget Intern"')
    boss = facts.parse_record('reports_to.acme | as_of: 2026-01-01 | source: owner "x" | '
                              'forms: cv=reporting to the CEO; abbr=CWO')
    other = facts.parse_record('reports_to.zeta | as_of: 2026-01-01 | source: owner "x" | '
                               'forms: cv=Zeta Boss')
    recs = {r.key: r for r in (title, boss, other)}
    kw = dict(path="output/x/112026-x-prep.md", audience="prose", as_at=date(2026, 11, 27),
              owner="Pat Example")
    held = facts.judge_text("| Widget Intern | Say CWO |", recs, **kw)
    assert [h["held"] for h in held] == ["guardrail"]
    counted = facts.judge_text("| Widget Intern | Say Zeta Boss |", recs, **kw)
    assert [h["held"] for h in counted] == [None]


def test_a_current_name_inside_the_stale_form_does_not_excuse_it():
    title = facts.parse_record('role_title.acme | as_of: 2026-11-26 | source: owner "x" | '
                               'forms: cv=Chief of Widgets | supersedes: "Aide to the Chief Widget '
                               'Officer" until 2026-11-26, source owner')
    boss = facts.parse_record('reports_to.acme | as_of: 2026-01-01 | source: owner "x" | '
                              'forms: name=Chief Widget Officer')
    hits = facts.judge_text("Pat was Aide to the Chief Widget Officer.",
                            {r.key: r for r in (title, boss)}, path="output/x/112726-x-prep.md",
                            audience="prose", as_at=date(2026, 11, 27), owner="Pat Example")
    assert [h["held"] for h in hits] == [None]


def test_nightly_short_keeps_counts_and_drops_hit_text(tmp_path):
    root = make_sweep_repo(tmp_path)
    rep = facts.nightly(root, date(2026, 11, 27), short=True)
    art = rep["scopes"]["artifacts"]
    assert art["hits"] == 4 and art["files"] >= 6
    assert all(set(h) == {"path", "line", "key", "kind"} for h in art["first_hits"])
    assert rep["drift"] is True


# ---------------------------------------------------------------- Codex r1 F1 (P0), recount defect

def _two(order):
    # The generic (held) record sorts FIRST when order is True and LAST when False, so the
    # key-sorted iteration in judge_text really meets both orders (Fable F11).
    gk, sk = ("a", "b") if order else ("b", "a")
    gen = facts.parse_record(f'{gk} | as_of: 2026-01-01 | source: owner "x" | forms: cv=A | '
                             'banned: "Widget Lead" generic')
    strict = facts.parse_record(f'{sk} | as_of: 2026-01-01 | source: owner "x" | forms: cv=B | '
                                'banned: "Widget Lead"')
    recs = [gen, strict] if order else [strict, gen]
    return facts.judge_text("Their Widget Lead joined.", {r.key: r for r in recs},
                            path="output/x/x.md", audience="prose", as_at=date(2026, 11, 27),
                            owner="Pat Example")


@pytest.mark.parametrize("order", [True, False])
def test_a_counted_duplicate_wins_over_a_held_one_whatever_the_record_order(order):
    hits = _two(order)
    assert [(h["line"], h["held"]) for h in hits] == [(1, None)]


@pytest.mark.parametrize("word,line", [
    ("no", "I left Acme now, as Widget Intern."),
    ("not", "Pat was nothing short of Widget Intern."),
    ("never", "Pat, Widget Intern, nevertheless shipped."),
    ("was", "Pat was Widget Intern."),
])
def test_guardrail_words_match_whole_words_only(cur, word, line):
    assert len(counted(line, cur)) == 1, word


@pytest.mark.parametrize("line", [
    "No Widget Intern on any CV.", "Pat is not the Widget Intern.",
    'The title was "Widget Intern" before the fix.', "Don't write Widget Intern.",
])
def test_guardrail_words_still_hold_as_whole_words(cur, line):
    assert counted(line, cur) == []


# ---------------------------------------------------------------- Codex r1 F2, F3, F4 (org ruling)

def test_a_closed_record_followed_by_an_unclosed_marker_is_an_error():
    line = ("<!-- fact: k | as_of: 2026-01-01 | source: agent | forms: cv=A --> "
            "<!-- fact: broken")
    recs, errs = facts.scan_text(line, "f.md")
    assert len(errs) == 1 and "does not close" in errs[0]


def test_get_fails_closed_on_a_trailing_unclosed_marker(tmp_path):
    root = make_repo(tmp_path / "repo")
    with open(root / "data/goals.md", "a") as fh:
        fh.write("<!-- fact: k | as_of: 2026-01-01 | source: agent | forms: cv=A --> "
                 "<!-- fact: broken\n")
    r = run(root, "get", "k")
    assert r.returncode == 2 and r.stdout == ""


def test_sweep_fails_closed_when_one_file_of_a_scope_is_unreadable(tmp_path):
    root = make_sweep_repo(tmp_path)
    (tmp_path / "a-dir.md").mkdir()
    with pytest.raises(facts.Unreadable, match="could not be read"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(tmp_path / "a-dir.md")])
    r = run(root, "sweep", "--copy", str(tmp_path / "a-dir.md"))
    assert r.returncode == 2 and r.stdout == ""


def test_sweep_fails_closed_on_a_missing_extra_copy(tmp_path):
    root = make_sweep_repo(tmp_path)
    with pytest.raises(facts.Unreadable, match="could not be read"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(tmp_path / "missing.md")])


def test_a_supersedes_date_for_one_audience_does_not_apply_to_another():
    r = facts.parse_record('k | as_of: 2026-10-01 | source: owner "x" | forms: cv=New | '
                           'supersedes: "Old Title" until cv 2026-09-01, source owner')
    kw = dict(path="output/x/112726-x-prep.md", as_at=date(2026, 11, 27), owner="Pat Example")
    assert facts.judge_text("Pat, Old Title.", {"k": r}, audience="prose", **kw) == []
    assert len(facts.judge_text("Pat, Old Title.", {"k": r}, audience="cv", **kw)) == 1


def test_sweep_fails_closed_on_an_invalid_utf8_scope_file(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "output/acme/112026-acme-prep.md").write_bytes(b"Pat \xff\xfe Widget Intern\n")
    with pytest.raises(facts.Unreadable, match="could not be read"):
        facts.sweep(root, date(2026, 11, 27))



# ---------------------------------------------------------------- Fable F3, F4, F7

def test_records_file_under_the_sealed_sibling_is_refused(tmp_path):
    root = make_sweep_repo(tmp_path)
    sealed = tmp_path / "repo-sealed"
    sealed.mkdir()
    rf = sealed / "records.md"
    rf.write_text(TITLE + "\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.load(root, rf)
    for args in (["get", "role_title.acme"], ["validate"], ["sweep"]):
        r = run(root, "--records", str(rf), *args)
        assert r.returncode == 2 and r.stdout == "", args


def test_a_home_symlinked_into_the_sealed_sibling_is_refused(tmp_path):
    root = make_sweep_repo(tmp_path)
    sealed = tmp_path / "repo-sealed"
    sealed.mkdir()
    (sealed / "x.md").write_text(TITLE + "\n")
    os.symlink(sealed / "x.md", root / "data/projects/linked.md")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.load(root)
    assert run(root, "get", "role_title.acme").returncode == 2


def test_sweep_exits_2_with_no_traceback_on_a_records_conflict(tmp_path):
    root = make_sweep_repo(tmp_path)
    with open(root / "data/profile.md", "a") as fh:
        fh.write('<!-- fact: role_title.acme | as_of: 2026-10-01 | source: owner "other" '
                 '| forms: cv=Different -->\n')     # same rank and date as TITLE: a conflict
    r = run(root, "sweep")
    assert r.returncode == 2 and r.stdout == ""
    assert "Traceback" not in r.stderr and "disagree" in r.stderr


def test_coached_answers_are_judged_once_as_artifacts_not_also_as_copies(tmp_path):
    root = make_sweep_repo(tmp_path)
    rep = facts.sweep(root, date(2026, 11, 27))
    copies = {h["path"] for h in rep["scopes"]["copies"]["hits"]}
    arts = {h["path"] for h in rep["scopes"]["artifacts"]["hits"]}
    assert "coaching/coached-answers/pitch.md" in arts
    assert "coaching/coached-answers/pitch.md" not in copies


# ---------------------------------------------------------------- Fable narrow 5.F1, 5.F2

def test_a_live_coached_answer_with_a_superseded_form_is_drift_whatever_its_file_date(tmp_path):
    root = make_sweep_repo(tmp_path)
    pitch = root / "coaching/coached-answers/pitch.md"
    pitch.write_text("I was Widget Boss there.\n")
    old = 1756684800          # 2025-09-01, before the form's until date
    os.utime(pitch, (old, old))
    rep = facts.sweep(root, date(2026, 11, 27))["scopes"]["artifacts"]
    hits = [h for h in rep["hits"] if h["path"] == "coaching/coached-answers/pitch.md"]
    assert [h["kind"] for h in hits] == ["superseded"]
    # A dated artifact of the same age is still judged at its own date (not a defect).
    assert "output/acme/090126-acme-cheat-sheet.md" not in {h["path"] for h in rep["hits"]}


def make_worktree(tmp_path) -> tuple:
    """A main checkout with a linked worktree, as git lays them out (a .git FILE in the
    worktree pointing at <main>/.git/worktrees/<name>)."""
    main = tmp_path / "repo"
    (main / ".git/worktrees/wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    make_sweep_repo(tmp_path / "wtbuild")
    (tmp_path / "wtbuild/repo").rename(wt)
    (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
    return main, wt


def test_from_a_worktree_the_main_checkouts_in_repo_sealed_tree_is_refused(tmp_path):
    main, wt = make_worktree(tmp_path)
    sealed = main / "data/project-background"
    sealed.mkdir(parents=True)
    rf = sealed / "records.md"
    rf.write_text(TITLE + "\n")
    assert sealed.resolve() in facts.sealed_roots(wt)
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.load(wt, rf)
    r = run(wt, "--records", str(rf), "get", "role_title.acme")
    assert r.returncode == 2 and r.stdout == ""


def test_a_profile_symlinked_into_a_sealed_tree_is_never_read_for_the_owner_name(tmp_path):
    # Codex follow-up F1 (P0): in --records mode the homes are not loaded, so owner_name()
    # was the only read of data/profile.md, and it had no sealed guard.
    main, wt = make_worktree(tmp_path)
    sealed = main / "data/project-background"
    sealed.mkdir(parents=True)
    (sealed / "profile.md").write_text("# Profile\n\n- **Name:** Sealed Name\n")
    (wt / "data/profile.md").unlink()
    os.symlink(sealed / "profile.md", wt / "data/profile.md")
    rf = tmp_path / "records.md"
    rf.write_text(TITLE + "\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.owner_name(wt)
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(wt, date(2026, 11, 27), rf)
    r = run(wt, "--records", str(rf), "sweep")
    assert r.returncode == 2 and r.stdout == "" and "Sealed Name" not in r.stderr


# ---------------------------------------------------------------- Fable 7.F1, 7.F2 (org ruling)

def _case_insensitive_fs(p: Path) -> bool:
    probe = p / "CaseProbe"
    probe.write_text("x")
    return (p / "caseprobe").exists()


def test_a_sealed_root_spelled_in_another_case_is_refused(tmp_path):
    if not _case_insensitive_fs(tmp_path):
        pytest.skip("case-variant paths only reach the file on a case-insensitive filesystem")
    root = make_sweep_repo(tmp_path)
    (tmp_path / "repo-sealed").mkdir()
    (tmp_path / "repo-sealed/x.md").write_text("sealed\n")
    variant = tmp_path / "REPO-Sealed" / "x.md"
    assert variant.exists()
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(variant)])


def _vault(tmp_path, root, rels):
    vault = tmp_path / "vault"
    (vault / "data/private").mkdir(parents=True)
    (vault / "data/open").mkdir(parents=True)
    (vault / "data/private/x.md").write_text("vault sealed\n")
    (vault / "data/open/y.md").write_text("Pat, fine.\n")
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools/.personal-vault.conf").write_text(f"{vault}\n")
    if rels is not None:
        (root / "tools/.sealed-folders.conf").write_text(rels)
    return vault


def test_a_copy_under_a_vault_sealed_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    vault = _vault(tmp_path, root, "data/private\n")
    assert (vault / "data/private").resolve() in facts.sealed_roots(root)
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "data/private/x.md")])
    facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "data/open/y.md")])


def test_with_no_sealed_folder_list_the_whole_vault_data_is_sealed(tmp_path, monkeypatch):
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    vault = _vault(tmp_path, root, None)
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "data/open/y.md")])


def test_a_malformed_sealed_folder_list_fails_closed_too(tmp_path, monkeypatch):
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    vault = _vault(tmp_path, root, "../outside\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "data/open/y.md")])


def test_a_configured_vault_folder_missing_on_disk_fails_closed(tmp_path, monkeypatch):
    # Codex final round F1 (P0): check_sealed_read treats a listed folder that does not exist
    # as "cannot tell which folder is sealed" and seals the vault's whole data/.
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    vault = _vault(tmp_path, root, "data/privte\n")     # a typo: no such folder
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "data/open/y.md")])


def test_a_listed_vault_folder_outside_data_stays_sealed_when_another_is_missing(tmp_path, monkeypatch):
    # Fable final 10.F1: the fallback must ADD the vault's data/ to the listed folders, as
    # check_sealed_read does, never replace them.
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    vault = _vault(tmp_path, root, "notes/private\ndata/typo\n")
    (vault / "notes/private").mkdir(parents=True)
    (vault / "notes/private/z.md").write_text("vault sealed\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(vault / "notes/private/z.md")])


def test_facts_takes_its_sealed_roots_from_the_hook_not_a_copy(tmp_path, monkeypatch):
    # One source of truth (org dc ruling): with no vault configured, the hook fails closed to
    # ../personal/data, and facts.py must too (Fable final 10.F2).
    monkeypatch.delenv("PERSONAL_VAULT_ROOT", raising=False)
    root = make_sweep_repo(tmp_path)
    (tmp_path / "personal/data").mkdir(parents=True)
    (tmp_path / "personal/data/n.md").write_text("vault\n")
    with pytest.raises(facts.Unreadable, match="sealed"):
        facts.sweep(root, date(2026, 11, 27), extra_copies=[str(tmp_path / "personal/data/n.md")])
    assert not hasattr(facts, "_vault_sealed")



# ---------------------------------------------------------------- red team C F1, F2 (org P0s)

@pytest.mark.parametrize("line", [
    "I was Widget Intern there, and I did not see the reorg coming.",
    "As Widget Intern I led the team; no one else owned the budget.",
    "Pat was Widget Intern and never missed a deadline.",
])
def test_a_negation_elsewhere_on_the_line_does_not_excuse_the_stale_form(cur, line):
    assert len(counted(line, cur)) == 1


@pytest.mark.parametrize("line", [
    "Never write Widget Intern.", "Don't say Widget Intern here.", "Pat is not the Widget Intern.",
    "No Widget Intern on any CV.", "Use the full title instead of Widget Intern.",
])
def test_a_negation_just_before_the_stale_form_still_holds(cur, line):
    assert counted(line, cur) == []


def test_nightly_reads_the_registered_copy_list(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "memory-copy.md").write_text("Pat was the Widget Intern.\n")
    rep = facts.nightly(root, date(2026, 11, 27))
    assert "memory-copy.md" in {h["path"] for h in rep["scopes"]["copies"]["hits"]}


@pytest.mark.parametrize("content", [None, "# only a comment\n"])
def test_nightly_fails_closed_without_a_registered_copy_list(tmp_path, content):
    root = make_sweep_repo(tmp_path)
    lst = root / "output/facts/copies.txt"
    lst.unlink()
    if content is not None:
        lst.write_text(content)
    rep = facts.nightly(root, date(2026, 11, 27))
    assert rep["drift"] is True and "copy list" in rep["error"]
    r = run(root, "sweep")
    assert r.returncode == 2 and r.stdout == ""


def test_cli_sweep_reads_the_registered_list_and_extra_copies(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "memory-copy.md").write_text("Pat was the Widget Intern.\n")
    r = run(root, "sweep", "--today", "2026-11-27")
    assert r.returncode == 1 and "memory-copy.md" in r.stdout


def test_generate_cv_cheatsheet_naming_is_in_the_artifact_scope(tmp_path):
    # Fable staged-hook review F1 (P0): /generate-cv writes MMDDYY-[role]-cheatsheet.md (no
    # hyphen); the glob only matched *cheat-sheet*, so most real cheat sheets were never read.
    root = make_sweep_repo(tmp_path)
    p = root / "output/acme/112726-ops-lead-cheatsheet.md"
    p.write_text("Pat was the Widget Intern.\n")
    assert p in facts.artifact_scope(root, "Pat Example")
    rep = facts.sweep(root, date(2026, 11, 27))
    assert "output/acme/112726-ops-lead-cheatsheet.md" in {
        h["path"] for h in rep["scopes"]["artifacts"]["hits"]}


def test_apply_application_answers_are_in_the_artifact_scope(tmp_path):
    # Fable staged-hook review F2 (folded in by org ruling): /apply writes employer-facing
    # answers to output/<slug>/MMDDYY-application-answers.md.
    root = make_sweep_repo(tmp_path)
    p = root / "output/acme/112726-application-answers.md"
    p.write_text("I was the Widget Intern there.\n")
    assert p in facts.artifact_scope(root, "Pat Example")


# ---------------------------------------------------------------- mutation A survivors (09ce692d)

def test_supersedes_needs_quoted_forms_and_a_two_token_until_at_most():
    with pytest.raises(facts.Malformed, match="supersedes needs quoted forms"):
        facts.parse_record('k | as_of: 2026-01-01 | source: agent | forms: cv=A | supersedes: Old')
    with pytest.raises(facts.Malformed, match="until for"):
        facts.parse_record('k | as_of: 2026-01-01 | source: agent | forms: cv=A | '
                           'supersedes: "Old" until cv 2026-01-01 extra')


def test_a_line_with_an_unclosed_marker_yields_no_record_from_it():
    line = ("<!-- fact: k | as_of: 2026-01-01 | source: agent | forms: cv=A --> "
            "<!-- fact: broken")
    recs, errs = facts.scan_text(line, "f.md")
    assert recs == [] and len(errs) == 1


def test_a_missing_home_is_named_in_the_error(tmp_path):
    root = make_repo(tmp_path / "repo")
    (root / "data/goals.md").unlink()
    with pytest.raises(facts.Unreadable, match="home missing: data/goals.md"):
        facts.home_paths(root)


# test_owner_name_is_empty_string_when_the_profile_cannot_be_decoded pinned the defect
# Codex 1641 F1 named; replaced by test_owner_name_raises_on_an_unreadable_profile (S2).


def test_facts_loads_by_file_path_from_an_unrelated_directory(tmp_path):
    # The hook and other callers may load facts.py by path; its own directory must go on
    # sys.path so its sibling imports (source_corrections) resolve. -I keeps the caller's
    # path out, so only facts.py's own insert can make the import work.
    code = ("import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('facts_by_path', {str(SCRIPT)!r}); "
            "m = importlib.util.module_from_spec(spec); sys.modules['facts_by_path'] = m; "
            "spec.loader.exec_module(m); print('ok')")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_loading_the_sealed_hook_restores_seal_repo_root(tmp_path, monkeypatch):
    root = make_sweep_repo(tmp_path)
    monkeypatch.setenv("SEAL_REPO_ROOT", "/some/where")
    facts.sealed_roots(root / "data")          # a fresh key, so the hook really loads
    assert os.environ["SEAL_REPO_ROOT"] == "/some/where"
    monkeypatch.delenv("SEAL_REPO_ROOT")
    facts.sealed_roots(root / "output")
    assert "SEAL_REPO_ROOT" not in os.environ


def test_audience_is_cv_for_yaml_and_prose_otherwise(tmp_path):
    assert facts._audience(tmp_path / "x.yaml") == "cv"
    assert facts._audience(tmp_path / "x.yml") == "cv"
    assert facts._audience(tmp_path / "x.md") == "prose"


def test_artifact_scope_keeps_only_named_text_files(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "output/acme/112726-acme-prep.pdf").write_text("x")
    (root / "output/acme/112726-notes.md").write_text("x")
    scope = {str(p.relative_to(root)) for p in facts.artifact_scope(root, "Pat Example")}
    assert "output/acme/112726-acme-prep.pdf" not in scope
    assert "output/acme/112726-notes.md" not in scope
    assert "output/acme/112026-acme-prep.md" in scope


def test_sweep_refuses_malformed_records(tmp_path):
    root = make_sweep_repo(tmp_path)
    with open(root / "data/goals.md", "a") as fh:
        fh.write("<!-- fact: broken | as_of: soon | source: agent | forms: cv=x -->\n")
    with pytest.raises(facts.Unreadable, match="malformed records"):
        facts.sweep(root, date(2026, 11, 27))


def test_nightly_records_an_unexpected_error_as_drift(tmp_path, monkeypatch):
    root = make_sweep_repo(tmp_path)
    def boom(*a, **k):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(facts, "sweep", boom)
    rep = facts.nightly(root, date(2026, 11, 27))
    assert rep["drift"] is True and "RuntimeError: unexpected" in rep["error"]


def test_get_error_messages_reach_stderr(tmp_path):
    root = make_repo(tmp_path / "repo")
    r = run(root, "get", "role_title.acme", "--audience", "spoken")
    assert "NO RECORD for role_title.acme in audience 'spoken'" in r.stderr
    with open(root / "data/profile.md", "a") as fh:
        fh.write('<!-- fact: role_title.acme | as_of: 2026-10-01 | source: owner "other" '
                 '| forms: cv=Different -->\n')
    r = run(root, "get", "role_title.acme")
    assert r.returncode == 2 and "ERROR:" in r.stderr and "disagree" in r.stderr
    with open(root / "data/goals.md", "a") as fh:
        fh.write("<!-- fact: broken | as_of: soon | source: agent | forms: cv=x -->\n")
    r = run(root, "get", "role_title.acme")
    assert "malformed record(s)" in r.stderr


def test_validate_reports_conflicts_and_keys_as_json(tmp_path):
    import json as _json
    root = make_repo(tmp_path / "repo")
    with open(root / "data/profile.md", "a") as fh:
        fh.write('<!-- fact: role_title.acme | as_of: 2026-10-01 | source: owner "other" '
                 '| forms: cv=Different -->\n')
    r = run(root, "validate")
    assert r.returncode == 1
    out = _json.loads(r.stdout)
    assert out["keys"] == ["role_title.acme"] and len(out["conflicts"]) == 1
    assert out["records"] == 2


def test_sweep_with_a_records_file_fails_closed_when_the_first_copy_is_unreadable(tmp_path):
    # Codex narrow 1 F1: with --records, load() never reads data/profile.md, so profile.md
    # (the first copy) can be the first file the sweep fails to read. That must still be
    # Unreadable naming the file, not a crash on text from no file.
    root = make_sweep_repo(tmp_path)
    rf = tmp_path / "records.md"
    rf.write_text(TITLE + "\n")
    (root / "data/profile.md").write_bytes(b"- **Name:** Pat Example\n\xff\xfe\n")
    with pytest.raises(facts.Unreadable, match="could not be read"):
        facts.sweep(root, date(2026, 11, 27), rf)


def test_the_sealed_rules_are_read_once_per_root_per_process(tmp_path, monkeypatch):
    # _sealed_hook's documented contract is "cached per root": one process judges every
    # file against one snapshot of the sealed rules, so the roots cannot change between the
    # records guard and the scope guards of a single run (Codex narrow 1 F2; org 67 ruling).
    import vault_paths
    monkeypatch.delenv(vault_paths.ENV_VAR, raising=False)
    root = make_sweep_repo(tmp_path)
    first = facts.sealed_roots(root)
    monkeypatch.setenv(vault_paths.ENV_VAR, str(root.parent / "another-vault"))
    assert facts.sealed_roots(root) == first
    # Positive control (KB item 9, finding 1644.F1): a fresh load under the changed variable
    # DOES give different roots, so the equality above is the cache at work and not a hook
    # that ignores PERSONAL_VAULT_ROOT (which would make both sides equal for the wrong reason).
    monkeypatch.setattr(facts, "_HOOKS", {})
    fresh = facts.sealed_roots(root)
    assert fresh != first
    assert (root.parent / "another-vault" / "data").resolve() in fresh


def _scan_text_continue_sites():
    """(line, col, op) for every bare `continue` in facts.scan_text, found from the source,
    never from a line number (the numbers drift)."""
    import ast
    src = Path(facts.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "scan_text")
    sites = [(n.lineno, n.col_offset, "DROP_CONTINUE") for n in ast.walk(fn)
             if isinstance(n, ast.Continue)]
    return src, tree, sites


def test_the_two_scan_text_continues_have_distinct_mutant_keys():
    # Findings 1642.F1 / 1644.F2: the two continues share one stripped source line, so
    # mutant_key alone gives them one key and one allowlist entry would waive both.
    # unique_keys (a159f61b) numbers the second site, so each needs its own entry.
    import mutation_check
    src, tree, sites = _scan_text_continue_sites()
    assert len(sites) == 2
    keys = mutation_check.unique_keys("tools/facts.py", tree, src.splitlines(), sites)
    assert len(set(keys.values())) == 2, keys


def test_the_scan_text_continue_allow_reason_states_the_keys_as_they_are():
    # The CAUTION in the entry's reason said the key also names the second continue and
    # would waive it (1642.F1 / 1644.F2). With per-site keys that is false: the entry covers
    # the first continue only, and the reason must say so and name the second site's key.
    import mutation_check
    src, tree, sites = _scan_text_continue_sites()
    keys = sorted(mutation_check.unique_keys("tools/facts.py", tree, src.splitlines(),
                                             sites).items())
    first_key, second_key = keys[0][1], keys[1][1]
    import json
    entries = json.loads((Path(facts.__file__).resolve().parent / "mutation-allow.json")
                         .read_text(encoding="utf-8"))
    reason = entries[first_key]
    assert "CAUTION" not in reason
    assert second_key.rsplit("::", 1)[1] in reason
    assert second_key not in entries     # the second continue is killed, never waived


# ---------------------------------------------------------------- S2 kb-sweep-1128 (overnight 11-28)
# Fable 1654 F1/F2/F5 and Codex 1641 F1: guardrail and negation rules excused real stale
# hits on live material (the Monday prep's primary-proof and cheat lines), the copy scope
# skipped the record homes, and an unreadable profile silently emptied the owner's name.

def _acme_pair():
    title = facts.parse_record('role_title.acme | as_of: 2026-11-26 | source: owner "x" | '
                               'forms: cv=Chief of Widgets | supersedes: "Aide to the CWO" '
                               'until 2026-11-26, source owner')
    boss = facts.parse_record('reports_to.acme | as_of: 2026-11-26 | source: owner "x" | '
                              'forms: name=Chief Widget Officer; abbr=CWO')
    espn = facts.parse_record('role_title.zeta | as_of: 2026-01-01 | source: owner "x" | '
                              'forms: cv=Analyst | banned: "Gizmo" generic')
    return {r.key: r for r in (title, boss, espn)}


KW = dict(path="output/x/112726-x-prep.md", audience="prose", as_at=date(2026, 11, 27),
          owner="Pat Example")


def test_naming_the_principal_the_stale_form_already_names_does_not_excuse_it():
    # Fable 1654 F1, live shape (prep :18): the stale title contains the boss's abbreviation,
    # and naming that boss again later on the line is the same principal, not a correction.
    hits = facts.judge_text("Acme, Aide to the CWO (2025-2026): worked with the CWO on goals.",
                            _acme_pair(), **KW)
    assert [(h["key"], h["held"]) for h in hits] == [("role_title.acme", None)]


def test_a_related_form_the_stale_form_does_not_contain_still_documents_the_fix():
    # The hook-parity case stays held: the line names the boss the stale form leaves out.
    title = facts.parse_record('role_title.acme | as_of: 2026-11-26 | source: owner "x" | '
                               'forms: cv=Chief of Widgets | banned: "Aide to the Widget Lead"')
    boss = facts.parse_record('reports_to.acme | as_of: 2026-11-26 | source: owner "x" | '
                              'forms: abbr=CWO')
    hits = facts.judge_text("Aide to the Widget Lead: it was the CWO.",
                            {r.key: r for r in (title, boss)}, **KW)
    assert [h["held"] for h in hits] == ["guardrail"]


def test_a_negation_in_the_previous_sentence_does_not_excuse_the_next():
    # Fable 1654 F5, live shape (prep :252): 'never "X." Acme = <stale>' - the never governs
    # the previous sentence. The banned generic form in that sentence stays held.
    line = 'Zeta = Analyst; never "Gizmo." Acme = Aide to the CWO; full title if asked.'
    hits = {h["key"]: h["held"] for h in facts.judge_text(line, _acme_pair(), **KW)}
    assert hits == {"role_title.zeta": "guardrail", "role_title.acme": None}


def test_a_negation_in_the_same_sentence_still_excuses():
    hits = facts.judge_text("Do not say Aide to the CWO.", _acme_pair(), **KW)
    assert [h["held"] for h in hits] == ["guardrail"]


def test_a_negation_before_a_quoted_form_still_excuses():
    # The sentence end INSIDE the quote after the form must not cut the window before it.
    hits = facts.judge_text('Never say "Aide to the CWO." Say the full title.', _acme_pair(), **KW)
    assert [h["held"] for h in hits] == ["guardrail"]


def test_the_copy_scope_includes_the_project_homes(tmp_path):
    # Fable 1654 F2: data/projects/*.md is where /generate-cv reads bullets from.
    root = make_repo(tmp_path / "repo")
    (root / "data/projects/beta.md").write_text("# Beta\n\nPat was Widget Intern at Acme.\n")
    rels = [os.path.relpath(p, root) for p in facts.copy_scope(root)]
    assert "data/projects/beta.md" in rels and "data/projects/acme.md" in rels


def test_a_record_comment_is_not_judged_as_prose():
    # The home line that holds the record names its banned and superseded forms; that is
    # the record, not a stale copy. Prose on the same line is still judged.
    recs = _acme_pair()
    rec_line = ('<!-- fact: role_title.acme | as_of: 2026-11-26 | source: owner "x" | '
                'forms: cv=Chief of Widgets | supersedes: "Aide to the CWO" until 2026-11-26 -->')
    assert facts.judge_text(rec_line, recs, **KW) == []
    hits = facts.judge_text("Pat, Aide to the CWO " + rec_line, recs, **KW)
    assert [h["held"] for h in hits] == [None]


def test_sweep_lists_a_stale_line_in_a_project_home(tmp_path):
    root = make_sweep_repo(tmp_path)
    (root / "data/projects/beta.md").write_text("# Beta\n\nPat Example, Widget Intern.\n")
    rep = facts.sweep(root, date(2026, 11, 27))
    assert ("data/projects/beta.md", 3) in {(h["path"], h["line"])
                                            for h in rep["scopes"]["copies"]["hits"]}


@pytest.mark.parametrize("bad", [b"- **Name:** Pat \xff\xfe Example\n", None])
def test_owner_name_raises_on_an_unreadable_profile(tmp_path, bad):
    # Codex 1641 F1: '' silently dropped surname-matched CVs from the artifact scope.
    root = make_repo(tmp_path / "repo")
    if bad is None:
        (root / "data/profile.md").unlink()
    else:
        (root / "data/profile.md").write_bytes(bad)
    with pytest.raises(facts.Unreadable, match="profile"):
        facts.owner_name(root)


def test_sweep_with_records_fails_closed_on_an_unreadable_profile(tmp_path):
    root = make_sweep_repo(tmp_path)
    rf = tmp_path / "records.md"
    rf.write_text(f"```\n{TITLE}\n```\n")
    # A profile that cannot be decoded already fails the copy scope; a MISSING one is
    # dropped by the copy glob, so owner_name was the only reader left to notice.
    (root / "data/profile.md").unlink()
    with pytest.raises(facts.Unreadable, match="profile"):
        facts.sweep(root, date(2026, 11, 27), records_file=rf)
    r = run(root, "--records", str(rf), "sweep", "--today", "2026-11-27")
    assert r.returncode == 2 and "profile" in r.stderr


@pytest.mark.parametrize("line", [
    "Never call Dr. Smith Aide to the CWO.",            # an abbreviation's period ends no sentence
    # (Codex's own "Do not describe Dr. Smith as X" puts "not" 5 words back, outside the
    # 4-word window on main as well: the parked 1612 F1 / 1654 F5 positional class.)
    "Never say e.g. Aide to the CWO.",
])
def test_a_same_sentence_ban_across_a_semicolon_or_abbreviation_still_excuses(line):
    # Codex 1669 F1 (P0): the sentence-end rule must not cut a same-sentence negation.
    hits = facts.judge_text(line, _acme_pair(), **KW)
    assert [h["held"] for h in hits] == ["guardrail"]


@pytest.mark.parametrize("line", [
    "Do not use Gizmo; Aide to the CWO.",           # the ban governs the first clause only
    "Do not use this title; Aide to the CWO.",      # known limit: reported, never excused
])
def test_a_ban_before_a_semicolon_does_not_excuse_the_next_clause(line):
    # Codex r2 P0 (round 2 of kb-sweep-1128): text cannot tell which clause a negation
    # governs across a semicolon, so the clause ends there and the error goes toward
    # reporting a line, never toward excusing a stale form.
    hits = {h["key"]: h["held"] for h in facts.judge_text(line, _acme_pair(), **KW)}
    assert hits["role_title.acme"] is None


# ---------------------------------------------------------------- set: the one writer

NEW = ('<!-- fact: reports_to.acme | as_of: 2026-10-02 | source: owner "name the CEO" '
       '| forms: cv=reporting to the CEO -->')


def _home(root):
    return (root / "data/projects/acme.md").read_text()


def test_set_writes_a_valid_record_under_its_field_line(tmp_path):
    root = make_repo(tmp_path)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**",
            "--record", NEW)
    assert r.returncode == 0, r.stderr
    lines = _home(root).splitlines()
    i = next(n for n, l in enumerate(lines) if "**Role:**" in l)
    # placed after the field line and the record already under it, indented like it
    assert lines[i + 1].strip() == TITLE
    assert lines[i + 2] == "  " + NEW
    assert run(root, "get", "reports_to.acme").stdout.strip() == "reporting to the CEO"


def test_set_refuses_a_malformed_record_and_writes_nothing(tmp_path):
    root = make_repo(tmp_path)
    before = _home(root)
    bad = NEW.replace("as_of: 2026-10-02", "as_of: 10/02/2026")
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**",
            "--record", bad)
    assert r.returncode == 1
    assert "YYYY-MM-DD" in r.stderr
    assert _home(root) == before


@pytest.mark.parametrize("record", [
    "fact: reports_to.acme | as_of: 2026-10-02 | source: agent | forms: cv=x",     # no comment
    NEW + " " + NEW,                                                               # two records
    NEW.replace("-->", ""),                                                        # unclosed
    NEW.replace("\n", "") + "\n" + NEW,                                            # two lines
    NEW + "\nstray text",                                                         # a record + a stray line
    NEW + "\r",                                                                   # a carriage return
    "note " + NEW,                                                                # text before the record
    NEW + " trailing",                                                            # text after it
])
def test_set_takes_exactly_one_closed_record_on_one_line(tmp_path, record):
    root = make_repo(tmp_path)
    before = _home(root)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**",
            "--record", record)
    assert r.returncode == 1, r.stdout
    assert _home(root) == before


def test_set_refuses_a_record_that_conflicts_with_one_in_the_homes(tmp_path):
    root = make_repo(tmp_path)
    before = _home(root)
    clash = TITLE.replace("cv=Chief of Widgets, Gadgets", "cv=Something Else")
    r = run(root, "set", "--home", "data/goals.md", "--under", "# Goals", "--record", clash)
    assert r.returncode == 1
    assert "disagree" in r.stderr
    assert _home(root) == before and (root / "data/goals.md").read_text() == "# Goals\n"


def test_set_refuses_a_file_that_is_not_a_home(tmp_path):
    root = make_repo(tmp_path)
    (root / "data/networking.md").write_text("# Net\n- **Role:** x\n")
    r = run(root, "set", "--home", "data/networking.md", "--under", "**Role:**", "--record", NEW)
    assert r.returncode == 2
    assert "not a home" in r.stderr
    assert "fact:" not in (root / "data/networking.md").read_text()


@pytest.mark.parametrize("anchor,why", [("**Nope:**", "no line"), ("Chief", "2 lines")])
def test_set_needs_an_anchor_matching_exactly_one_line(tmp_path, anchor, why):
    root = make_repo(tmp_path)
    (root / "data/projects/acme.md").write_text(
        "# Acme Chief\n\n- **Role:** Chief of Widgets\n")
    before = _home(root)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", anchor, "--record", NEW)
    assert r.returncode == 2
    assert why in r.stderr
    assert _home(root) == before


def test_set_ignores_the_anchor_inside_a_fact_record(tmp_path):
    """An anchor text that also sits inside a record line still names the one field line."""
    root = make_repo(tmp_path)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "Chief of Widgets",
            "--record", NEW)
    assert r.returncode == 0, r.stderr


def test_set_is_idempotent(tmp_path):
    root = make_repo(tmp_path)
    args = ("set", "--home", "data/projects/acme.md", "--under", "**Role:**", "--record", NEW)
    assert run(root, *args).returncode == 0
    once = _home(root)
    r = run(root, *args)
    assert r.returncode == 0 and '"unchanged"' in r.stdout
    assert _home(root) == once


def test_set_refuses_when_a_home_already_holds_a_malformed_record(tmp_path):
    root = make_repo(tmp_path)
    (root / "data/goals.md").write_text("# Goals\n<!-- fact: broken -->\n")
    before = _home(root)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**", "--record", NEW)
    assert r.returncode == 2
    assert _home(root) == before


def test_set_dry_run_writes_nothing_and_reports_the_line(tmp_path):
    root = make_repo(tmp_path)
    before = _home(root)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**",
            "--record", NEW, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert '"dry-run"' in r.stdout and '"line": 5' in r.stdout
    assert _home(root) == before


def test_set_refuses_a_home_reached_through_the_sealed_sibling(tmp_path):
    root = make_repo(tmp_path / "repo")
    sealed = tmp_path / (root.name + "-sealed")
    sealed.mkdir()
    target = sealed / "acme.md"
    target.write_text("# Acme\n- **Role:** x\n")
    (root / "data/projects/acme.md").unlink()
    (root / "data/projects/acme.md").symlink_to(target)
    r = run(root, "set", "--home", "data/projects/acme.md", "--under", "**Role:**", "--record", NEW)
    assert r.returncode == 2
    assert "fact:" not in target.read_text()


# ---------------------------------------------------------------- a stale form inside a current one

PREFIX = ('<!-- fact: role_title.acme | as_of: 2026-11-28 | source: owner "B" '
          '| forms: cv=Chief of Widgets, Gadgets, and Head of Ops; '
          'spoken=chief of widgets to the widget officer '
          '| supersedes: "Chief of Widgets, Gadgets" until cv 2026-11-28, prose 2026-11-28, '
          'source owner; "Chief of Widgets to the Widget Officer" until prose 2026-11-26, source owner -->')


def _prefix_cur():
    [r], _ = facts.scan_text(PREFIX, "data/projects/acme.md")
    return {r.key: r}


def test_a_superseded_form_inside_the_current_form_is_not_a_hit():
    hits = facts.judge_text("- Chief of Widgets, Gadgets, and Head of Ops at Acme",
                            _prefix_cur(), path="output/acme/120126-acme-prep.md",
                            audience="prose", as_at=date(2026, 12, 1))
    assert hits == []


def test_the_superseded_short_form_alone_still_counts():
    hits = facts.judge_text("- Chief of Widgets, Gadgets at Acme", _prefix_cur(),
                            path="output/acme/120126-acme-prep.md", audience="prose",
                            as_at=date(2026, 12, 1))
    assert [(h["form"], h["held"]) for h in hits] == [("Chief of Widgets, Gadgets", None)]


def test_coached_answers_are_judged_as_spoken():
    assert facts._audience(Path("coaching/coached-answers/pitch.md")) == "spoken"
    assert facts._audience(Path("output/acme/x-prep.md")) == "prose"
    assert facts._audience(Path("output/acme/x.yaml")) == "cv"
    # a form superseded only in writing is not stale when spoken
    hits = facts.judge_text("I was chief of widgets to the widget officer", _prefix_cur(),
                            path="coaching/coached-answers/pitch.md", audience="spoken",
                            as_at=date(2026, 12, 1))
    assert hits == []


def test_a_coached_answer_is_judged_as_prose_for_a_record_without_a_spoken_form(cur):
    hits = facts.judge_text("I was Widget Boss there.", cur,
                            path="coaching/coached-answers/pitch.md", audience="spoken",
                            as_at=date(2026, 11, 27))
    assert [h["kind"] for h in hits] == ["superseded"]


def test_set_refusal_message_is_the_reason_alone(tmp_path):
    root = make_repo(tmp_path)
    (root / "data/networking.md").write_text("# Net\n- **Role:** x\n")
    r = run(root, "set", "--home", "data/networking.md", "--under", "**Role:**", "--record", NEW)
    assert r.stderr.startswith("REFUSED: data/networking.md is not a home")
    assert "('" not in r.stderr


def test_set_under_a_last_line_without_newline(tmp_path):
    root = make_repo(tmp_path)
    (root / "data/goals.md").write_text("# Goals\n- Base floor: x")
    r = run(root, "set", "--home", "data/goals.md", "--under", "Base floor", "--record", NEW)
    assert r.returncode == 0, r.stderr
    assert (root / "data/goals.md").read_text() == f"# Goals\n- Base floor: x\n  {NEW}\n"


def test_set_main_returns_0(tmp_path):
    root = make_repo(tmp_path)
    assert facts.main(["--repo-root", str(root), "set", "--home", "data/projects/acme.md",
                       "--under", "**Role:**", "--record", NEW]) == 0


def test_a_spoken_form_does_not_excuse_the_same_text_superseded_in_writing():
    """Review 1749.F1 / 1748.F1 / 1753.F1 / 1750.F1: the spoken form equals a form
    superseded for prose; in a written artifact it is stale, not covered."""
    hits = facts.judge_text("I was Chief of Widgets to the Widget Officer.", _prefix_cur(),
                            path="output/acme/120126-acme-prep.md", audience="prose",
                            as_at=date(2026, 12, 1))
    assert [(h["form"], h["held"]) for h in hits] == [("Chief of Widgets to the Widget Officer", None)]


def test_the_full_cv_title_still_covers_the_short_form_in_prose():
    """The owner's case: a prose line naming the full title (without the reporting line)
    contains the superseded short form; the cv form, current everywhere, covers it."""
    hits = facts.judge_text("Chief of Widgets, Gadgets, and Head of Ops, 2025-2026",
                            _prefix_cur(), path="output/acme/120126-acme-prep.md",
                            audience="prose", as_at=date(2026, 12, 1))
    assert hits == []


def test_set_under_a_record_line_without_newline_keeps_records_on_separate_lines(tmp_path):
    """1748.F4 (P1 item 7): the last record under the field lacks a trailing newline."""
    root = make_repo(tmp_path)
    (root / "data/projects/acme.md").write_text(f"# Acme\n- **Role:** Chief\n  {TITLE}")
    args = ("set", "--home", "data/projects/acme.md", "--under", "**Role:**", "--record", NEW)
    assert run(root, *args).returncode == 0
    lines = (root / "data/projects/acme.md").read_text().splitlines()
    assert lines[-2].strip() == TITLE and lines[-1].strip() == NEW
    r = run(root, *args)
    assert '"unchanged"' in r.stdout


def test_artifact_scope_finds_cvs_by_the_stripped_stem(tmp_path):
    """1753.F2 / 1748.F3 (P0-B): O'Brien's CVs are named MMDDYY-obrien.yaml."""
    (tmp_path / "output/acme").mkdir(parents=True)
    cv = tmp_path / "output/acme/120126-obrien.yaml"
    cv.write_text("cv: {}\n")
    assert cv in facts.artifact_scope(tmp_path, "Pat O'Brien")


# ---------------------------------------------------------------- review round 2 (S2, 2026-11-28; org 1e ruling 14:05)

@pytest.mark.parametrize("part,old,new", [
    ("banned", '| banned: "Widget Intern"; "Engagement Lead" generic ', '| banned: "Widget Intern" '),
    ("rule", "| rule: full title everywhere ", "| rule: full title on the CV only "),
    ("supersedes", 'until cv 2026-09-01, prose 2026-10-01', 'until cv 2026-09-02, prose 2026-10-01'),
])
def test_set_refuses_a_same_date_record_that_differs_outside_the_forms(tmp_path, part, old, new):
    """r2 1353 G2 F1 (P0 R2-A): only forms were compared, so the amendment was written and
    max() kept the earlier record."""
    root = make_repo(tmp_path)
    assert TITLE.count(old) == 1, part
    amended = TITLE.replace(old, new)
    r = run(root, "set", "--home", "data/goals.md", "--under", "# Goals", "--record", amended)
    assert r.returncode == 1, (part, r.stdout, r.stderr)
    assert "disagree" in r.stderr
    assert (root / "data/goals.md").read_text() == "# Goals\n"


def test_a_cv_stem_is_matched_as_a_whole_part_of_the_file_name(tmp_path):   # r2 1353 G3 F1
    root = make_repo(tmp_path)
    d = root / "output/acme"
    d.mkdir(parents=True)
    (d / "acme.md").write_text("# Acme\n")
    frame = d / "frame.yaml"
    frame.write_text("x: 1\n")
    cv = d / "112826-ram-v2.yaml"
    cv.write_text("x: 1\n")
    scope = facts.artifact_scope(root, "Pat Ram")
    assert cv in scope and frame not in scope


# ---------------------------------------------------------------- Q56 b: written supersession reaches spoken

SPOKEN_REC = ('<!-- fact: role_title.acme | as_of: 2026-11-28 | source: owner "B" '
              '| forms: cv=Chief of Widgets; spoken=the widget chief '
              '| supersedes: "Widget Boss" until prose 2026-11-01, source owner -->')


def _spoken_cur():
    [r], _ = facts.scan_text(SPOKEN_REC, "data/projects/acme.md")
    return {r.key: r}


def test_a_written_supersession_applies_to_spoken_answers():
    # Q56 b (owner ruling 2026-11-28): a record with its own spoken form still carries a date
    # given only for writing over to spoken answers.
    hits = facts.judge_text("I was Widget Boss there.", _spoken_cur(),
                            path="coaching/coached-answers/pitch.md", audience="spoken",
                            as_at=date(2026, 12, 1))
    assert [(h["form"], h["kind"]) for h in hits] == [("Widget Boss", "superseded")]


def test_a_written_supersession_is_not_stale_in_speech_before_its_date():
    hits = facts.judge_text("I was Widget Boss there.", _spoken_cur(),
                            path="coaching/coached-answers/pitch.md", audience="spoken",
                            as_at=date(2026, 10, 1))
    assert hits == []


def test_a_spoken_date_on_the_record_wins_over_the_written_one():
    rec = SPOKEN_REC.replace("until prose 2026-11-01", "until prose 2026-11-01, spoken 2027-01-01")
    [r], _ = facts.scan_text(rec, "data/projects/acme.md")
    hits = facts.judge_text("I was Widget Boss there.", {r.key: r},
                            path="coaching/coached-answers/pitch.md", audience="spoken",
                            as_at=date(2026, 12, 1))
    assert hits == []



# --- mutation survivors (S1 7161c0a6): owner_first returns '' with no profile, else the first name

def test_owner_first_is_the_lowercased_first_name(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/profile.md").write_text("# P\n\n- **Name:** Robin Quillfeather\n")
    assert facts.owner_first(tmp_path) == "robin"


def test_owner_first_is_empty_text_without_a_profile_or_name(tmp_path):
    assert facts.owner_first(tmp_path) == ""
    (tmp_path / "data").mkdir()
    (tmp_path / "data/profile.md").write_text("# P\n")
    assert facts.owner_first(tmp_path) == ""


# ---------------------------------------------------------------- F44: import-cv writes Location

def _import_cv_profile_template() -> str:
    """The profile block /import-cv writes (its Step 3a markdown fence), read from the skill."""
    text = (REPO / ".claude/skills/import-cv/SKILL.md").read_text(encoding="utf-8")
    start = text.index("#### 3a: Profile")
    fence = text.index("```markdown\n", start) + len("```markdown\n")
    return text[fence:text.index("```", fence)]


def test_the_import_cv_profile_template_gives_the_cv_a_location(tmp_path):
    """F44 (2026-11-29): the template wrote Born and Address and no Location, and the CV reads
    Location only (Address is never parsed, org ruling 14:30), so every /import-cv user's CV
    had no location. Fill the template as /import-cv would and read it as /generate-cv does."""
    samples = {"Name": "Alex Example", "Location": "Austin, TX"}

    def fill(line):
        label = re.match(r"^\s*-\s*\*\*([^:*]+):\*\*", line)
        value = samples.get(label.group(1), "x") if label else "x"
        return re.sub(r"\[[^\]]*\]", value, line)

    body = "\n".join(fill(l) for l in _import_cv_profile_template().splitlines())
    (tmp_path / "data").mkdir()
    (tmp_path / "data/profile.md").write_text(body, encoding="utf-8")
    assert facts.owner_profile(tmp_path)["location"] == "Austin, TX"


def test_the_import_cv_template_keeps_location_apart_from_the_street_address():
    tpl = _import_cv_profile_template()
    loc = [l for l in tpl.splitlines() if l.lstrip().startswith("- **Location:**")]
    assert len(loc) == 1 and "street" in loc[0].lower()


def test_import_cv_merge_rules_add_a_field_an_existing_profile_lacks():
    """Fable r1 F6: profiles written before the Location line existed have none, and the merge
    rules covered only filled fields and TODOs. Prose check: the rule must be stated."""
    text = (REPO / ".claude/skills/import-cv/SKILL.md").read_text(encoding="utf-8")
    rules = text[text.index("**Merge rules:**", text.index("#### 3a: Profile")):
                 text.index("#### 3b:")]
    assert "lacks" in rules and "Location" in rules


# ---------------------------------------------------------------- docs row (KB item 10, 13)
# docs/tools-reference.md's facts.py row is what a reader trusts for what sweep checks and
# when each command exits 2. Findings 1652.F2-F4 and 1654.F6: it named the copy list alone,
# omitted coached answers, and listed too few exit-2 causes. Each test reads the row.

def _facts_row() -> str:
    text = (REPO / "docs/tools-reference.md").read_text(encoding="utf-8")
    return next(l for l in text.splitlines() if l.startswith("| `facts.py` |"))


def _clause(cmd: str) -> str:
    """The row's text for one subcommand: from its `name` to the next subcommand's."""
    row = _facts_row()
    start = row.index(f"`{cmd}")
    nxt = [row.index(f"; `{c}", start) for c in ("get", "validate", "sweep", "set", "owner")
           if f"; `{c}" in row[start + 1:] and row.index(f"; `{c}", start) > start]
    return row[start:min(nxt)] if nxt else row[start:]


def test_docs_row_names_the_built_in_copy_scope():
    # 1652.F2: copy_scope always checks COPY_SCOPE, not only the registered list.
    sweep = _clause("sweep")
    for g in facts.COPY_SCOPE:
        assert f"`{g}`" in sweep, g
    assert "output/facts/copies.txt" in sweep and "--copy" in sweep


def test_docs_row_names_every_sweep_exit_2_cause():
    # 1652.F3: an empty scope, zero records and a conflicting record also exit 2.
    sweep = _clause("sweep")
    for cause in ("empty scope", "no fact records", "conflict", "malformed",
                  "unreadable", "sealed", "copy list"):
        assert cause in sweep, cause


def test_docs_row_says_validate_exits_2_on_an_unreadable_or_sealed_input():
    # 1652.F4: validate exits 2 when a home or the --records file is unreadable or sealed.
    validate = _clause("validate")
    assert "exit 2" in validate or "exits 2" in validate
    assert "unreadable" in validate and "sealed" in validate


def test_docs_row_names_coached_answers_and_the_profile_exit():
    # 1654.F6: coached answers are in the artifact scope, and a missing or sealed home or an
    # unreadable profile also stops the sweep.
    sweep = _clause("sweep")
    assert "coaching/coached-answers/" in sweep
    assert "profile" in sweep and "missing" in sweep


# ---------------------------------------------------------------- 1654.F5 (KB item 13)
# A negation anywhere in the 4 words before a stale form held the hit: "Pat had no team as
# Widget Intern" was excused because "no" governs "team". A negation now excuses only when
# it governs the form: every word between them is an article, a saying or naming verb (and
# the name after "call"/"describe"), a copula, or a word for the form itself ("title").

@pytest.mark.parametrize("line", [
    "Pat had no team as Widget Intern.",
    "Pat never shipped as Widget Intern.",
    "Not much changed when Pat became Widget Intern.",
    "We avoided layoffs; Pat, Widget Intern.",
    "Pat did not stay long as the Widget Intern.",
])
def test_a_negation_that_governs_another_word_does_not_excuse_the_form(cur, line):
    assert len(counted(line, cur)) == 1, line


@pytest.mark.parametrize("line", [
    "Never use the title Widget Intern.",
    "Pat was never the Widget Intern.",
    "Do not write it as Widget Intern.",
    "Wrong: Widget Intern.",
    "Avoid Widget Intern.",
    # Real-data shapes from the 2026-12-01 sweep diff (main checkout), with
    # placeholder text: a negation naming a quoted phrase that holds the form, and one
    # governing a slash list or a hyphenated modifier before it.
    'Pat was an analyst, NOT "ran Widget Intern" work.',
    'Do not say "led Widget Intern" in the pitch.',
    "Fit gap: no paid/Widget Intern experience.",
    "Fit gap: no hands-on paid/Widget Intern experience.",
])
def test_a_negation_that_governs_the_form_still_excuses(cur, line):
    assert counted(line, cur) == [], line


# ---------------------------------------------------------------- 1652.F1 (KB item 10)
# tools/count-report-allow.json's facts.py reason states which constructs the reach detector
# flags and which one is a false positive. It cited line numbers, and they drifted (on
# b74fc31f it named 283, 447, 583, 650 and 685; the detector flagged 300, 679, 810, 955,
# 1039, 1061, 1086 and 1121). The reason now names functions; this test applies the detector
# exactly as test_tools_announce_reach does and requires the same set of functions.

def _reach_flagged_functions() -> set[str]:
    import ast
    import test_tools_announce_reach as reach
    src = (REPO / "tools/facts.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = {n.lineno for n in ast.walk(tree)
             if (isinstance(n, ast.JoinedStr) and reach._fstring_counts(n))
             or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "print" and reach._print_counts(n))}
    funcs = [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)]
    out = set()
    for ln in lines:
        inner = [f for f in funcs if f.lineno <= ln <= f.end_lineno]
        out.add(min(inner, key=lambda f: f.end_lineno - f.lineno).name if inner else "<module>")
    return out


def test_count_report_reason_names_the_functions_the_detector_flags():
    import json
    reason = json.loads((REPO / "tools/count-report-allow.json").read_text(encoding="utf-8"))
    reason = reason["tools/facts.py"]
    import ast
    defined = {f.name for f in ast.walk(ast.parse((REPO / "tools/facts.py").read_text(
        encoding="utf-8"))) if isinstance(f, ast.FunctionDef)}
    named = {n for n in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\(\)", reason) if n in defined}
    assert named == _reach_flagged_functions(), (named, _reach_flagged_functions())
    assert not re.search(r"\blines? \d", reason), reason
    assert "_sealed_hook() is the one false positive" in reason, reason
