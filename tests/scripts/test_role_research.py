"""tools/role_research.py, the nightly research job (S2, role-research-1209).

Network is injected: `exa` returns canned search results and `Boards(reader=...)` returns
canned board roles, so every row runs offline on a throwaway repo root.
"""
from __future__ import annotations

import json
import plistlib
import sys
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import role_research as rr  # noqa: E402
from tools.career_scanner import dedup, scanner  # noqa: E402

GOALS = """# Goals
Last reviewed: 2026-12-01

- **Family A, x:** deployment strategist, support lead, partner manager, ops lead. Works with users.
- **Family B, y:** an early project coordinator, RevOps, or planning and operations role (note, was "x"). Internal.
"""
TODAY = date(2026, 12, 9)
SF_POLICY = REPO / "tests" / "fixtures" / "location" / "sf-policy.yaml"


# ----------------------------------------------------------------------------- titles

TITLE_CASES = [
    pytest.param(GOALS, {"A": ["deployment strategist", "support lead", "partner manager",
                               "ops lead"],
                         "B": ["project coordinator", "RevOps", "planning and operations"]},
                 id="both-families"),
    pytest.param("- **Family A, x:** Deployment Lead.", {"A": ["Deployment Lead"]}, id="one-family"),
    pytest.param("no family lines here", {}, id="none"),
    pytest.param("- **Family A, x:** a Project Coordinator (to the CEO), or a Program Lead",
                 {"A": ["Project Coordinator", "Program Lead"]}, id="parenthetical-and-articles"),
    pytest.param("- **Family A, x:** ops lead, Ops Lead.", {"A": ["ops lead"]}, id="dedupe-case"),
    pytest.param("- **Family C, x:** ops lead.", {}, id="family-c-ignored"),
]


@pytest.mark.parametrize("text,expected", TITLE_CASES)
def test_family_titles(text, expected):
    assert rr.family_titles(text) == expected


def test_build_queries_one_per_title_per_group():
    t = {"A": ["a1", "a2"], "B": ["b1"]}
    qs = rr.build_queries(t, 30)
    assert len(qs) == 3 * len(rr.SITE_GROUPS)
    assert qs[0]["source"] == "research: exa ats"
    assert "jobs.ashbyhq.com" in qs[0]["domains"]
    assert all(q["days"] == 30 for q in qs)
    assert {q["source"] for q in qs} == {g for g, _ in rr.SITE_GROUPS}


# ----------------------------------------------------------------------------- URLs

URL_CASES = [
    pytest.param("https://jobs.ashbyhq.com/acme/1234-abcd", ("ashby", "acme", "1234-abcd"), id="ashby"),
    pytest.param("https://jobs.ashbyhq.com/acme/1234/application", ("ashby", "acme", "1234"),
                 id="ashby-application"),
    pytest.param("https://boards.greenhouse.io/acme/jobs/555", ("greenhouse", "acme", "555"), id="gh"),
    pytest.param("https://job-boards.greenhouse.io/acme/jobs/555?gh_src=x",
                 ("greenhouse", "acme", "555"), id="gh-new-host"),
    pytest.param("https://jobs.lever.co/acme/uuid-1", ("lever", "acme", "uuid-1"), id="lever"),
    pytest.param("https://www.ycombinator.com/companies/acme/jobs/77-project-coordinator",
                 ("yc", "acme", "77"), id="yc"),
    pytest.param("https://wellfound.com/jobs/123-chief", None, id="wellfound-other"),
    pytest.param("https://jobs.ashbyhq.com/acme", None, id="ashby-board-not-posting"),
    pytest.param("https://boards.greenhouse.io/acme", None, id="gh-board-not-posting"),
    pytest.param("", None, id="empty"),
]


@pytest.mark.parametrize("url,expected", URL_CASES)
def test_classify_url(url, expected):
    got = rr.classify_url(url)
    assert (got and (got["ats"], got["slug"], got["posting_id"])) == expected or \
        (got is None and expected is None)


RESULT_TITLE_CASES = [
    pytest.param("Customer Deployment Manager @ Example Co", None, ("Customer Deployment Manager", "Example Co"), id="at-sign"),
    pytest.param("Job Application for Head of Ops at Acme", None, ("Head of Ops", "Acme"), id="gh-form"),
    pytest.param("Project Coordinator at Acme | Y Combinator", None, ("Project Coordinator", "Acme"), id="yc-form"),
    pytest.param("Project Coordinator at Acme • San Francisco", None, ("Project Coordinator", "Acme"), id="bullet"),
    pytest.param("Acme - Project Coordinator", "lever", ("Project Coordinator", "Acme"), id="lever-form"),
    pytest.param("Acme - Project Coordinator", "ashby", ("", ""), id="dash-not-lever-unresolved"),
    pytest.param("Deployment Strategist", None, ("", ""), id="bare-title-unresolved"),
    pytest.param("", None, ("", ""), id="empty"),
]


@pytest.mark.parametrize("text,ats,expected", RESULT_TITLE_CASES)
def test_split_result_title(text, ats, expected):
    assert rr.split_result_title(text, ats) == expected


ROLE_STRING_CASES = [
    pytest.param("Project Coordinator, Northwind (Developer Tools, Seed, backed by Example Ventures), SF",
                 ("Project Coordinator", "Northwind"), id="normal"),
    pytest.param("Federal Project Coordinator, Acme (Telecom, Series C), : Springfield, VA",
                 ("Federal Project Coordinator", "Acme"), id="colon-location"),
    pytest.param("Project Coordinator", ("", ""), id="no-company"),
    pytest.param("", ("", ""), id="empty"),
    # a comma inside the title: the company is the field before the "(context)"
    pytest.param("Project Coordinator, Growth, Northwind (Robotics, Seed), Denver",
                 ("Project Coordinator, Growth", "Northwind"), id="comma-title-suffix"),
    pytest.param("Senior Manager, Project Coordinator, Acme Labs (Logistics, Series D), Austin",
                 ("Senior Manager, Project Coordinator", "Acme Labs"), id="comma-title-prefix"),
    pytest.param("Project Coordinator, Sales & Partner Success, Example Co (Retail, Series A), Remote",
                 ("Project Coordinator, Sales & Partner Success", "Example Co"), id="comma-title-ampersand"),
    pytest.param("Project Coordinator (Ops), Finance, Northwind (Energy, Series B), Boston",
                 ("Project Coordinator, Finance", "Northwind"), id="paren-then-comma-title"),
    pytest.param("Project Coordinator (to the President), Acme (Climate, Seed), Seattle",
                 ("Project Coordinator", "Acme"), id="paren-in-title"),
    pytest.param("Project Coordinator (Early Hire), Acme (Robotics, Series A), Austin/ Remote (EU)",
                 ("Project Coordinator", "Acme"), id="paren-in-location"),
    pytest.param("Project Coordinator / COO, Northwind (Agtech, Pre-seed), Columbus, OH / Remote",
                 ("Project Coordinator / COO", "Northwind"), id="slash-title-comma-location"),
    pytest.param("Project Coordinator, Acme (Gaming, Pre-se", ("Project Coordinator", "Acme"),
                 id="truncated-context"),
    # round 3 (Codex 2734.F1/F2, Fable 2735.F1), RULING Q156 b: the "(context)" is the
    # LAST parenthetical followed by a comma (the location) or ending the line, so a
    # title's own parenthetical never becomes the company; a company ending in a legal
    # suffix keeps the field before it
    pytest.param("Project Coordinator, Operations (Ops, Strategy), Acme (Climate, Seed), Seattle",
                 ("Project Coordinator, Operations", "Acme"), id="comma-title-own-paren"),
    pytest.param("Project Coordinator, Growth (B2B), Northwind (Robotics), Denver",
                 ("Project Coordinator, Growth", "Northwind"), id="comma-title-own-paren-short"),
    pytest.param("Project Coordinator, (Stealth) Acme (Fintech), NYC",
                 ("Project Coordinator", "Acme"), id="paren-before-company"),
    pytest.param("Project Coordinator, Acme, Inc. (Software, Series A), San Francisco",
                 ("Project Coordinator", "Acme, Inc."), id="company-comma-inc"),
    pytest.param("Head of Operations, Northwind, LLC (Energy, Seed), Austin",
                 ("Head of Operations", "Northwind, LLC"), id="company-comma-llc"),
    pytest.param("Project Coordinator, Growth, Acme Labs, Ltd. (Retail, Series B), London",
                 ("Project Coordinator, Growth", "Acme Labs, Ltd."), id="comma-title-and-company-ltd"),
    pytest.param("Project Coordinator, Acme Inc. (Software, Series A), Remote",
                 ("Project Coordinator", "Acme Inc."), id="company-suffix-no-comma"),
    pytest.param("Project Coordinator (CEO Office), Growth, Acme (AI, Seed), SF/ Remote (US)",
                 ("Project Coordinator, Growth", "Acme"), id="paren-title-comma-paren-location"),
    pytest.param("Project Coordinator, Acme (Gaming)", ("Project Coordinator", "Acme"),
                 id="context-ends-line"),
    pytest.param("Inc. (Software), Remote", ("", ""), id="suffix-only-no-title"),
    pytest.param("Project Coordinator (Office (EMEA) of the CEO), Acme (AI, Seed), SF",
                 ("Project Coordinator", "Acme"), id="nested-paren-in-title"),
    pytest.param("Project Coordinator, Acme (AI (agents), Seed), SF",
                 ("Project Coordinator", "Acme"), id="nested-paren-in-context"),
    pytest.param("Acme (AI, Seed), SF", ("", ""), id="no-title-field"),
    # an inner parenthetical followed by a comma is not a context: only a whole group is
    pytest.param("Project Coordinator, Acme (AI (agents), Seed) hiring now", ("", ""),
                 id="nested-inner-comma-not-context"),
    # noise-shaped lines (invented): no "(context)" after a comma, so no role
    pytest.param("A monthly digest of new operator, finance, and strategy openings.",
                 ("", ""), id="noise-boilerplate"),
    pytest.param("This week, I spoke with Jane Doe, who runs Example Co, about hiring.",
                 ("", ""), id="noise-sentence-commas"),
    pytest.param("Mastodon.", ("", ""), id="noise-link-word"),
    pytest.param("#2: A new interview is out:", ("", ""), id="noise-podcast"),
]


@pytest.mark.parametrize("text,expected", ROLE_STRING_CASES)
def test_parse_role_string(text, expected):
    assert rr.parse_role_string(text) == expected


def test_slug_candidates():
    assert rr.slug_candidates("Acme Labs, Inc.") == ["acmelabsinc", "acme-labs-inc"]
    assert rr.slug_candidates("Northwind") == ["northwind"]
    assert rr.slug_candidates("") == []


FIND_CASES = [
    pytest.param("https://jobs.ashbyhq.com/acme/p1", "p1", True, id="same-url"),
    pytest.param("https://jobs.ashbyhq.com/acme/p1/application", "p1", True, id="application-suffix"),
    pytest.param("https://boards.greenhouse.io/acme/jobs/9", "9", True, id="id-in-own-site-url"),
    pytest.param("https://jobs.ashbyhq.com/acme/p2", "p2", False, id="gone"),
]


@pytest.mark.parametrize("url,pid,found", FIND_CASES)
def test_find_posting(url, pid, found):
    roles = [{"url": "https://jobs.ashbyhq.com/acme/p1"},
             {"url": "https://acme.example/careers?gh_jid=9"}]
    assert (rr.find_posting(roles, url, pid) is not None) is found


# ----------------------------------------------------------------------------- window

WINDOW_CASES = [
    pytest.param({}, None, (30, "first run"), id="first-run-30"),
    pytest.param({"last_success": "2026-12-07"}, None, (2, "since"), id="since-last-run"),
    pytest.param({"last_success": "2026-12-09"}, None, (1, "since"), id="same-day-min-1"),
    pytest.param({"last_success": "garbage"}, None, (30, "first run"), id="unreadable-is-first"),
    pytest.param({"last_success": "2026-12-07"}, 5, (5, "--days"), id="override"),
]


@pytest.mark.parametrize("last,override,expected", WINDOW_CASES)
def test_window_days(last, override, expected):
    days, src = rr.window_days(last, TODAY, override)
    assert days == expected[0] and src.startswith(expected[1])


# ----------------------------------------------------------------------------- end to end

def _root(tmp_path: Path, pipeline: str | None = None) -> Path:
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "tools").mkdir()
    (root / "data" / "goals.md").write_text(GOALS, encoding="utf-8")
    (root / "data" / "scan-targets.yaml").write_text(
        "x-lane-filters: [project coordinator, deployment strategist]\nx-lane-excludes: [intern]\n",
        encoding="utf-8")
    if pipeline is None:   # a readable pipeline that names none of the fixture companies
        pipeline = PIPE_HEADER + _pipe_row("Zeta Corp", "Operations Lead", "Applied")
    (root / "data" / "job-pipeline.md").write_text(pipeline, encoding="utf-8")
    (root / "data" / "location.yaml").write_text(SF_POLICY.read_text(encoding="utf-8"),
                                                 encoding="utf-8")
    return root


BOARD = {
    ("ashby", "acme"): ([{"title": "Deployment Strategist", "url": "https://jobs.ashbyhq.com/acme/p1",
                          "location": "Singapore", "secondary_locations": ["San Francisco"],
                          "compensation_summary": "$180K", "published_at": "2026-12-01"},
                         {"title": "Software Engineer", "url": "https://jobs.ashbyhq.com/acme/p9",
                          "location": "San Francisco"}], []),
    ("ashby", "deadco"): ([], [{"reason": "HTTP 404"}]),
    ("lever", "beta"): ([{"title": "Project Coordinator", "url": "https://jobs.lever.co/beta/u1",
                          "location": "London"}], []),
    ("ashby", "northwind"): ([{"title": "Project Coordinator", "url": "https://jobs.ashbyhq.com/northwind/r1",
                            "location": "San Francisco"}], []),
}


def _reader(ats, slug):
    return BOARD.get((ats, slug.lower()), ([], [{"reason": "HTTP 404"}]))


HITS = [
    {"title": "Deployment Strategist @ Acme", "url": "https://jobs.ashbyhq.com/acme/p1"},   # live, secondary SF
    {"title": "Software Engineer @ Acme", "url": "https://jobs.ashbyhq.com/acme/p9"},       # title cut
    {"title": "Deployment Strategist @ Acme", "url": "https://jobs.ashbyhq.com/acme/gone"}, # dead
    {"title": "Project Coordinator @ DeadCo", "url": "https://jobs.ashbyhq.com/deadco/x"},       # fetch failed
    {"title": "Beta - Project Coordinator", "url": "https://jobs.lever.co/beta/u1"},              # location cut
    {"title": "Project Coordinator", "url": "https://jobs.ashbyhq.com/acme/p3"},                 # unresolved
    {"title": "Project Coordinator at Gamma • SF", "url": "https://wellfound.com/jobs/1-cos"},   # other host
]


def _exa_once(hits):
    calls = []

    def exa(q):
        calls.append(q)
        return (list(hits) if len(calls) == 1 else list(hits[:1])), None
    return exa, calls


def _run(root, **kw):
    exa, calls = kw.pop("exa", None) or _exa_once(HITS)
    s = rr.run(root, TODAY, exa=exa, boards=rr.Boards(reader=_reader), **kw)
    return s, calls


def _queue(root):
    return json.loads(scanner.role_queue_path(root).read_text(encoding="utf-8"))


def test_run_counts_and_queue(tmp_path):
    root = _root(tmp_path)
    s, calls = _run(root, max_queries=2)
    assert s["queries_planned"] == 7 * len(rr.SITE_GROUPS) and s["queries_run"] == 2
    assert len(calls) == 2
    assert s["window_days"] == 30 and s["window_source"] == "first run"
    assert (s["unique_postings"], s["unresolved_company"], s["parser_host"], s["other_host"]) == (7, 1, 5, 1)
    assert (s["live"], s["dead"], s["fetch_failed"]) == (3, 1, 1)
    assert s["cut"]["title"] == 1 and s["cut"]["location"] == 1
    assert s["to_queue"] == 2 and s["queue"]["added"] == 2
    assert s["last_run_written"] is False          # 2 of 28 queries: the window stays (F4)
    assert s["scope_lines"][0].startswith("scope: unique postings from 2 of 28 planned")
    assert "population 7 | included 4" in s["scope_lines"][0]
    assert "population 4 | included 2" in s["scope_lines"][1]
    new = {r["url"]: r for r in _queue(root)["new"]}
    acme = new["https://jobs.ashbyhq.com/acme/p1"]
    assert acme["company"] == "Acme" and acme["board_slug"] == "acme"
    assert acme["source"] == "research: exa ats" and acme["family_match"] == "A"
    assert acme["secondary_locations"] == ["San Francisco"] and acme["posted_pay"] == "$180K"
    gamma = new["https://wellfound.com/jobs/1-cos"]
    assert gamma["api_confirmed"] is False and gamma["company"] == "Gamma"
    assert gamma["location"] == "location unverified"          # F1: never a silent pass
    assert acme["location"] == "Singapore"                     # a known location is kept
    assert not (root / rr.LAST_RUN_REL).exists()


def test_second_run_proposes_nothing_again(tmp_path):
    root = _root(tmp_path)
    _run(root)
    s, _ = _run(root, max_queries=1)
    assert s["queue"]["added"] == 0 and s["queue"]["skipped_seen"] == 2
    assert s["window_source"].startswith("since")


def test_scan_seen_role_is_not_proposed(tmp_path):
    root = _root(tmp_path)
    dedup.save_seen(root, {"https://jobs.ashbyhq.com/acme/p1": {"first_seen": "2026-11-01",
                                                                "company": "Acme", "title": ""}})
    s, _ = _run(root, max_queries=1)
    assert s["queue"]["skipped_seen"] == 1 and s["queue"]["added"] == 1


def test_failed_query_keeps_window(tmp_path):
    root = _root(tmp_path)
    s, _ = _run(root, max_queries=1, exa=(lambda q: ([], "Exa HTTP 500"), []))
    assert s["queries_failed"] == 1 and s["last_run_written"] is False
    assert not (root / rr.LAST_RUN_REL).exists()


def test_no_titles_is_not_a_success(tmp_path):
    root = _root(tmp_path)
    (root / "data" / "goals.md").write_text("# Goals\n", encoding="utf-8")
    s, calls = _run(root)
    assert s["queries_planned"] == 0 and calls == [] and s["last_run_written"] is False
    assert s["query_errors"]


PIPE_HEADER = ("# Pipeline\n\n| Company | Role | Stage | Updated | Next | CV | Notes | URL |\n"
               "|---|---|---|---|---|---|---|---|\n")


def _pipe_row(company, role, stage):
    return f"| {company} | {role} | {stage} | 2026-10-01 | - | - | - | http://x |\n"


# (pipeline row, which cut takes the Gamma role, possible_match on the queued row)
PIPE_CASES = [
    pytest.param(_pipe_row("Gamma", "Head of Partnerships", "Withdrawn"), "pipeline_company", None,
                 id="closed-company-other-role-dropped-by-name"),
    pytest.param(_pipe_row("Gamma", "Head of Partnerships", "Rejected"), "pipeline_history", None,
                 id="declined-company-held-back"),
    pytest.param(_pipe_row("Gamma Labs", "Head of Partnerships", "Applied"), None, "Gamma Labs",
                 id="near-name-kept-as-possible-match"),
]


@pytest.mark.parametrize("row,cut,possible", PIPE_CASES)
def test_pipeline_checks(tmp_path, row, cut, possible):
    root = _root(tmp_path, pipeline=PIPE_HEADER + row)
    s, _ = _run(root, max_queries=1)
    queued = {r["url"]: r for r in _queue(root)["new"]}
    gamma = "https://wellfound.com/jobs/1-cos"
    if cut:
        assert s["cut"][cut] == 1 and gamma not in queued
    else:
        assert gamma in queued and queued[gamma].get("possible_match") == possible


# (how the pipeline is unreadable, a word the refusal names)
UNREADABLE_PIPE_CASES = [
    pytest.param("", "empty", id="empty-file"),
    pytest.param(None, "cannot read", id="missing-file"),
    pytest.param("# Pipeline\n\nno table here\n", "no pipeline header", id="no-header"),
    pytest.param(PIPE_HEADER, "zero rows", id="header-no-rows"),
]


@pytest.mark.parametrize("content,word", UNREADABLE_PIPE_CASES)
def test_unreadable_pipeline_refuses_and_writes_nothing(tmp_path, capsys, content, word):
    """F2: an unreadable pipeline never fails open. The run refuses before any Exa
    query, writes no queue, seen-set or last-run file, and the CLI exits nonzero."""
    root = _root(tmp_path)
    pipe = root / "data" / "job-pipeline.md"
    if content is None:
        pipe.unlink()
    else:
        pipe.write_text(content, encoding="utf-8")
    calls = []
    with pytest.raises(rr.PipelineRefused, match=word):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert not (root / rr.LAST_RUN_REL).exists()
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert word in capsys.readouterr().err
    assert not scanner.role_queue_path(root).exists()


def test_drop_pipeline_companies_unreadable_raises(tmp_path):
    role = {"company": "Gamma", "title": "Project Coordinator", "url": "u", "source": "s"}
    with pytest.raises(rr.PipelineRefused):
        rr.drop_pipeline_companies([role], tmp_path / "none.md")


def test_writes_only_under_repo_root(tmp_path):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    before = {p for p in tmp_path.rglob("*")}
    _run(root, max_queries=1)
    after = {p for p in tmp_path.rglob("*")}
    assert all(root in p.parents or p == root for p in after - before), after - before


# ----------------------------------------------------------------------------- newsletter

EDITION = ("Some intro\n"
           "Project Coordinator, Northwind (Developer Tools, Seed), SF [ https://substack.com/redirect/1 ]\n"
           "Project Coordinator, Unknownco (Fintech), NYC [ https://substack.com/redirect/2 ]\n")


NEWS_CASES = [
    # (files in inbox, last edition done, editions read, strings, resolved)
    pytest.param({"20261209-1-alirohdejobs-edition-281-ali-rohde-jobs.md": EDITION}, 0, [281], 2, 1,
                 id="raw-edition-read"),
    pytest.param({"20261209-alirohde-edition-281-triage.md": EDITION}, 0, [], 0, 0,
                 id="triage-file-ignored"),
    pytest.param({"20261209-1-alirohdejobs-edition-281-ali-rohde-jobs.md": EDITION}, 281, [], 0, 0,
                 id="already-read-edition-skipped"),
    pytest.param({}, 0, [], 0, 0, id="empty-inbox"),
]


@pytest.mark.parametrize("files,done,eds,strings,resolved", NEWS_CASES)
def test_newsletter(tmp_path, files, done, eds, strings, resolved):
    root = _root(tmp_path)
    (root / "inbox").mkdir()
    for name, text in files.items():
        (root / "inbox" / name).write_text(text, encoding="utf-8")
    out = rr.newsletter_roles(root, {"last_alirohde_edition": done},
                              rr.Boards(reader=_reader), {"B": ["project coordinator"]})
    summ = out["summary"]
    assert summ["edition_numbers"] == eds and summ["role_strings"] == strings
    assert summ["resolved"] == resolved and summ["unresolved"] == strings - resolved
    in_inbox = sum(1 for n in files if "triage" not in n)
    assert "kept 48 h" in summ["scope"]
    assert f"population {in_inbox} | included {len(eds)}" in summ["scope"]
    assert f"population {strings} | included {resolved}" in summ["strings_scope"]
    for r in out["roles"]:
        assert r["source"] == "newsletter: Ali Rohde Jobs edition 281"
        assert r["company"] == "Northwind" and r["url"] == "https://jobs.ashbyhq.com/northwind/r1"


def test_newsletter_edition_advances_last_run(tmp_path):
    root = _root(tmp_path)
    (root / "inbox").mkdir()
    (root / "inbox" / "20261209-1-alirohdejobs-edition-281-ali-rohde-jobs.md").write_text(
        EDITION, encoding="utf-8")
    s, _ = _run(root)          # a full run: a truncated one writes no last-run (F4)
    assert s["newsletter"]["resolved"] == 1
    assert json.loads((root / rr.LAST_RUN_REL).read_text())["last_alirohde_edition"] == 281
    assert any(r["source"].startswith("newsletter:") for r in _queue(root)["new"])


# ----------------------------------------------------------------------------- CLI + plist

CLI_CASES = [
    pytest.param(["--today", "12/09/2026"], 2, id="bad-date"),
    pytest.param(["--today", "2026-12-09", "--days", "0"], 2, id="days-zero"),
]


@pytest.mark.parametrize("argv,code", CLI_CASES)
def test_cli_usage_errors(argv, code):
    assert rr.main(argv) == code


PLIST = REPO / "tools" / "launchd" / "com.nickmagnuson.jobsearch.role-research.plist"


def test_plist_shape():
    text = PLIST.read_text(encoding="utf-8")
    p = plistlib.loads(PLIST.read_bytes())
    assert p["Label"] == "com.nickmagnuson.jobsearch.role-research"
    assert p["StartCalendarInterval"] == {"Hour": 4, "Minute": 30}
    cmd = p["ProgramArguments"][-1]
    assert '"__REPO_ROOT__/tools/role_research.py"' in cmd and "--today" in cmd
    assert "install: default" not in text          # it spends money: optional, armed by hand
    assert p["StandardOutPath"].startswith("__REPO_ROOT__/tools/launchd/logs/")
    assert p["RunAtLoad"] is False


# ----------------------------------------------------------------------------- mutation rows

FAMILY_MATCH_CASES = [
    pytest.param("Senior Deployment Strategist", "", "A", id="family-a"),
    pytest.param("Project Coordinator to the CEO", "", "B", id="family-b"),
    pytest.param("Office Manager", "B", "B", id="no-match-default"),
    pytest.param("Office Manager", "", "", id="no-match-empty"),
]


@pytest.mark.parametrize("title,default,expected", FAMILY_MATCH_CASES)
def test_family_match(title, default, expected):
    t = {"A": ["deployment strategist"], "B": ["project coordinator"]}
    assert rr.family_match(title, t, default) == expected


class _Proc:
    def __init__(self, out, returncode=0):
        self.stdout, self.returncode, self.stderr = out, returncode, ""


EXA_CASES = [
    pytest.param('{"results": [{"url": "u"}], "error": null}', ([{"url": "u"}], None), id="ok"),
    pytest.param('{"results": [], "error": "Exa HTTP 500"}', ([], "Exa HTTP 500"), id="error"),
    pytest.param("not json", ([], "JSONDecodeError"), id="bad-json"),
    pytest.param('{"results": [], "error": null}', ([], None), id="a-true-zero"),
]


@pytest.mark.parametrize("out,expected", EXA_CASES)
def test_run_exa(monkeypatch, out, expected):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return _Proc(out)
    monkeypatch.setattr(rr.subprocess, "run", fake_run)
    q = {"query": "project coordinator job San Francisco", "days": 7, "domains": ["a.com", "b.com"]}
    results, err = rr.run_exa(q, 5, REPO)
    assert results == expected[0]
    assert (err is None) if expected[1] is None else expected[1] in err
    cmd = seen["cmd"]
    assert cmd[1].endswith("tools/exa_search.py") and cmd[2] == q["query"]
    assert cmd[cmd.index("--include-domains") + 1] == "a.com,b.com"
    assert cmd[cmd.index("--days") + 1] == "7" and cmd[cmd.index("--num") + 1] == "5"


def test_run_exa_subprocess_failure(monkeypatch):
    def boom(cmd, **kw):
        raise rr.subprocess.TimeoutExpired(cmd, 90)
    monkeypatch.setattr(rr.subprocess, "run", boom)
    results, err = rr.run_exa({"query": "q", "days": 1, "domains": []}, 5, REPO)
    assert results == [] and "TimeoutExpired" in err


NORM_CASES = [
    pytest.param("https://jobs.ashbyhq.com/acme/p1/application", "jobs.ashbyhq.com/acme/p1", id="application"),
    pytest.param("https://Jobs.AshbyHQ.com/acme/P1/?x=1#y", "jobs.ashbyhq.com/acme/p1", id="case-query-slash"),
]


@pytest.mark.parametrize("url,expected", NORM_CASES)
def test_norm_url(url, expected):
    assert rr.norm_url(url) == expected


def test_split_result_title_lever_bare_title_unresolved():
    assert rr.split_result_title("Deployment Strategist", "lever") == ("", "")


def test_boards_reads_each_board_once():
    calls = []
    b = rr.Boards(reader=lambda ats, slug: calls.append((ats, slug)) or ([], []))
    b.get("ashby", "Acme")
    b.get("ashby", "acme")
    b.get("lever", "acme")
    assert calls == [("ashby", "Acme"), ("lever", "acme")]


def test_read_board_dispatch(monkeypatch):
    import ats_board
    from tools.career_scanner import yc
    got = {}
    monkeypatch.setattr(ats_board, "read_board",
                        lambda ats, slug, comp=False: got.setdefault("rb", (ats, slug, comp)) and ([{"t": 1}], []))
    monkeypatch.setattr(yc, "fetch_yc_detailed",
                        lambda slug, errors, descriptions=True: got.setdefault("yc", (slug, descriptions)) and [{"t": 2}])
    assert rr._read_board("ashby", "acme") == ([{"t": 1}], [])
    assert got["rb"] == ("ashby", "acme", True)
    got.clear()
    rr._read_board("lever", "acme")
    assert got["rb"] == ("lever", "acme", False)
    assert rr._read_board("yc", "acme") == ([{"t": 2}], [])
    assert got["yc"] == ("acme", False)

    def raises(slug, errors, descriptions=True):
        raise ValueError("bad page")
    monkeypatch.setattr(yc, "fetch_yc_detailed", raises)
    roles, errors = rr._read_board("yc", "acme")
    assert roles == [] and "ValueError" in errors[0]["reason"]


FIND_MORE = [
    pytest.param([{"url": "https://x.example/a"}, {"url": "https://jobs.ashbyhq.com/acme/p1"}],
                 "https://jobs.ashbyhq.com/acme/p1", "", 1, id="exact-url-no-id"),
    pytest.param([{"url": "https://x.example/a"}], "https://jobs.ashbyhq.com/acme/p1", "", None,
                 id="no-id-no-match"),
]


@pytest.mark.parametrize("roles,url,pid,index", FIND_MORE)
def test_find_posting_more(roles, url, pid, index):
    got = rr.find_posting(roles, url, pid)
    assert got is (roles[index] if index is not None else None)


def test_raw_editions_shapes(tmp_path):
    assert rr.raw_editions(tmp_path / "missing") == {}
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for name in ("1-alirohdejobs-edition-281-a.md", "2-alirohdejobs-edition-281-full.md",
                 "3-alirohdejobs-edition-282-x.md", "4-alirohdejobs-edition-282-y.md",
                 "alirohde-notes.md", "other-edition-5.md"):
        (inbox / name).write_text("x", encoding="utf-8")
    eds = rr.raw_editions(inbox)
    assert sorted(eds) == [281, 282]
    assert eds[281].name == "2-alirohdejobs-edition-281-full.md"
    assert eds[282].name == "3-alirohdejobs-edition-282-x.md"


def test_resolve_newsletter_role_paths():
    def reader(ats, slug):
        if (ats, slug) == ("ashby", "acmelabs"):
            return [], [{"reason": "HTTP 404"}]
        if (ats, slug) == ("greenhouse", "acmelabs"):
            return [{"title": "Project Coordinator", "url": ""},
                    {"title": "Office Manager", "url": "https://gh/1"},
                    {"title": "Project Coordinator", "url": "https://gh/2"}], []
        return [], [{"reason": "HTTP 404"}]
    b = rr.Boards(reader=reader)
    r = rr.resolve_newsletter_role("Project Coordinator", "Acme Labs", b)
    assert r["url"] == "https://gh/2" and r["ats"] == "greenhouse" and r["board_slug"] == "acmelabs"
    assert rr.resolve_newsletter_role("", "Acme Labs", b) is None
    assert rr.resolve_newsletter_role("Head of Ops", "Acme Labs", b) is None


# (scan-targets.yaml content, None = no file) -- Fable r2 F1: no title filter is a refusal
LANE_REFUSE_CASES = [
    pytest.param(None, id="missing-file"),
    pytest.param("x-lane-filters: [unclosed\n", id="malformed-yaml"),
    pytest.param("- just\n- a list\n", id="not-a-mapping"),
    pytest.param("x-lane-excludes: [intern]\n", id="no-filters-key"),
    pytest.param("x-lane-filters: []\n", id="empty-filters"),
    pytest.param("x-lane-filters: notalist\n", id="filters-not-a-list"),
    # round 3 (Codex 2734.F3, Fable 2735.F2/F3), RULING Q156 b: every filter item must be
    # a non-blank string; a blank one is found in every title and passes them all
    pytest.param("x-lane-filters: ['']\n", id="blank-item"),
    pytest.param("x-lane-filters: ['   ']\n", id="whitespace-item"),
    pytest.param("x-lane-filters:\n- project coordinator\n-\n", id="null-item"),
    pytest.param("x-lane-filters: [project coordinator, 7]\n", id="number-item"),
    pytest.param("x-lane-filters: [[project coordinator]]\n", id="list-item"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: ['']\n", id="blank-exclude"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: [intern, ~]\n",
                 id="null-exclude"),
    pytest.param(b"x-lane-filters: [project coordinator\xff]\n", id="bad-bytes"),
]


@pytest.mark.parametrize("content", LANE_REFUSE_CASES)
def test_no_title_filter_refuses_before_any_query(tmp_path, capsys, content):
    root = _root(tmp_path)
    st = root / "data" / "scan-targets.yaml"
    if content is None:
        st.unlink()
    elif isinstance(content, bytes):
        st.write_bytes(content)
    else:
        st.write_text(content, encoding="utf-8")
    calls = []
    with pytest.raises(rr.LaneFiltersRefused):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert not (root / rr.LAST_RUN_REL).exists()
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "title filter" in capsys.readouterr().err


def test_lane_filters_reads_includes_and_excludes(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "scan-targets.yaml").write_text(
        "x-lane-filters: [project coordinator]\nx-lane-excludes: [intern]\n", encoding="utf-8")
    assert rr.lane_filters(tmp_path) == (["project coordinator"], ["intern"])


def test_drop_pipeline_companies_empty(tmp_path):
    assert rr.drop_pipeline_companies([], tmp_path / "none.md") == ([], 0)


def test_run_clean_has_no_query_errors_and_failed_query_named(tmp_path):
    root = _root(tmp_path)
    s, _ = _run(root, max_queries=1)
    assert s["query_errors"] == []
    root2 = _root(tmp_path / "b")
    s2, _ = _run(root2, max_queries=2, exa=(lambda q: ([], "Exa HTTP 500"), []))
    assert s2["query_errors"] == ["research: exa ats / deployment strategist: Exa HTTP 500",
                                  "research: exa ats / support lead: Exa HTTP 500"]
    assert s2["results"] == 0 and s2["unique_postings"] == 0


def test_main_passes_args_and_prints(monkeypatch, capsys, tmp_path):
    got = {}

    def fake_run(root, today, days=None, max_queries=None, num=10):
        got.update(root=root, today=today, days=days, max_queries=max_queries, num=num)
        return {"scope_lines": ["scope: x | population 1 | included 1"], "n": 1}
    monkeypatch.setattr(rr, "run", fake_run)
    code = rr.main(["--today", "2026-12-09", "--repo-root", str(tmp_path), "--days", "3",
                    "--max-queries", "4", "--num", "7"])
    assert code == 0
    assert got == {"root": tmp_path.resolve(), "today": TODAY, "days": 3, "max_queries": 4, "num": 7}
    out = capsys.readouterr()
    assert json.loads(out.out) == {"scope_lines": ["scope: x | population 1 | included 1"], "n": 1}
    assert "scope: x | population 1" in out.err
    rr.main(["--today", "2026-12-09"])
    assert got["root"] == REPO.resolve() and got["days"] is None and got["num"] == 10


# (queries run, queries failed, exit code, words on stderr) -- F3
EXIT_CASES = [
    pytest.param(4, 4, 1, "all 4 Exa queries failed", id="all-failed"),
    pytest.param(4, 1, 0, "Exa queries failed: 1 of 4 tried", id="partial"),
    pytest.param(4, 0, 0, None, id="none-failed"),
    pytest.param(0, 0, 0, None, id="no-queries-run"),
]


@pytest.mark.parametrize("ran,failed,code,words", EXIT_CASES)
def test_main_exit_on_failed_queries(monkeypatch, capsys, ran, failed, code, words):
    monkeypatch.setattr(rr, "run", lambda *a, **k: {"queries_run": ran, "queries_failed": failed,
                                                    "scope_lines": []})
    assert rr.main(["--today", "2026-12-09"]) == code
    err = capsys.readouterr().err
    if words:
        assert words in err
    else:
        assert "failed" not in err


def test_no_family_titles_exits_nonzero(tmp_path, capsys):
    """F3: a goals.md with no Family A/B titles plans 0 queries; the nightly job must not
    exit 0 on that, or it is a silent no-op every night."""
    root = _root(tmp_path)
    (root / "data" / "goals.md").write_text("# Goals\n", encoding="utf-8")
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 1
    assert "no Family A/B titles" in capsys.readouterr().err
    assert not (root / rr.LAST_RUN_REL).exists()


def test_all_queries_failing_end_to_end_exits_nonzero(tmp_path, monkeypatch, capsys):
    root = _root(tmp_path)
    real = rr.run
    monkeypatch.setattr(rr, "run", lambda *a, **k: real(
        *a, **{**k, "exa": lambda q: ([], "Exa HTTP 500"), "boards": rr.Boards(reader=_reader)}))
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root), "--max-queries", "3"]) == 1
    assert "all 3 Exa queries failed" in capsys.readouterr().err


# (--max-queries, whether the window advances) -- F4: only over days actually searched
TRUNCATION_CASES = [
    pytest.param(0, False, id="zero-queries"),
    pytest.param(1, False, id="one-of-28"),
    pytest.param(27, False, id="all-but-one"),
    pytest.param(28, True, id="exactly-all"),
    pytest.param(None, True, id="no-cap"),
]


@pytest.mark.parametrize("cap,advances", TRUNCATION_CASES)
def test_window_advances_only_when_every_query_ran(tmp_path, cap, advances):
    root = _root(tmp_path)
    s, calls = _run(root, max_queries=cap)
    assert s["last_run_written"] is advances
    assert (root / rr.LAST_RUN_REL).exists() is advances
    if advances:
        last = json.loads((root / rr.LAST_RUN_REL).read_text())
        assert last["last_success"] == "2026-12-09"


# (--max-queries) a run that searched less than the plan leaves an existing last-run as it was
@pytest.mark.parametrize("cap", [pytest.param(0, id="zero"), pytest.param(1, id="one")])
def test_truncated_run_leaves_existing_last_run_byte_identical(tmp_path, cap):
    root = _root(tmp_path)
    path = root / rr.LAST_RUN_REL
    path.parent.mkdir(parents=True)
    path.write_text('{"last_success": "2026-12-01", "last_alirohde_edition": 280}', encoding="utf-8")
    before = path.read_bytes()
    s, calls = _run(root, max_queries=cap)
    assert len(calls) == cap and s["queries_planned"] == 28 and s["queries_run"] == cap
    assert s["window_days"] == 8 and s["last_run_written"] is False
    assert path.read_bytes() == before


def test_main_usage_messages(capsys):
    assert rr.main(["--today", "bad"]) == 2
    assert "--today is not YYYY-MM-DD" in capsys.readouterr().err
    assert rr.main(["--today", "2026-12-09", "--days", "0"]) == 2
    assert "--days must be at least 1" in capsys.readouterr().err


def test_script_entry_from_another_directory(tmp_path):
    import subprocess
    r = subprocess.run([sys.executable, str(REPO / "tools" / "role_research.py"), "--today", "bad"],
                       cwd=str(tmp_path), capture_output=True, text=True, timeout=60,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2, r.stderr
    assert "--today is not YYYY-MM-DD" in r.stderr


def test_resolve_newsletter_role_skips_failed_board_and_empty_title():
    def reader(ats, slug):
        if ats == "ashby":   # a failed read that still returned rows must not be used
            return [{"title": "Project Coordinator", "url": "https://bad/1"}], [{"reason": "HTTP 500"}]
        if ats == "greenhouse":
            return [{"title": "", "url": "https://gh/empty"}], []
        return [], [{"reason": "HTTP 404"}]
    b = rr.Boards(reader=reader)
    assert rr.resolve_newsletter_role("Project Coordinator", "Acme", b) is None
    assert rr.resolve_newsletter_role("", "Acme", b) is None


# ----------------------------------------------------------------------------- location policy

SG_BOARD = {("ashby", "acme"): ([{"title": "Deployment Strategist",
                                  "url": "https://jobs.ashbyhq.com/acme/sg1",
                                  "location": "Singapore"}], [])}
SG_HIT = [{"title": "Deployment Strategist @ Acme", "url": "https://jobs.ashbyhq.com/acme/sg1"}]

# (what $JOBSEARCH_LOCATION_CONFIG names before the run, as a worktree or a shell might have it)
ENV_CASES = [
    pytest.param("missing", id="worktree-env-names-no-file"),
    pytest.param("unset", id="worktree-env-unset"),
    pytest.param("permissive", id="env-names-another-policy"),
]


@pytest.mark.parametrize("env", ENV_CASES)
def test_run_uses_the_roots_policy_and_cuts_singapore(tmp_path, monkeypatch, env):
    """A run from a worktree layout (no policy beside the code) still reads the root's
    data/location.yaml, so a Singapore-only role is cut, and the env is restored after."""
    from tools.career_scanner.company_scorer import LOCATION_CONFIG_ENV
    root = _root(tmp_path)
    before = {"missing": str(tmp_path / "worktree" / "data" / "location.yaml"),
              "unset": None,
              "permissive": str(tmp_path / "remote-ok.yaml")}[env]
    if env == "permissive":
        Path(before).write_text("home:\n  terms: [singapore]\nremote: pass\n", encoding="utf-8")
    if before is None:
        monkeypatch.delenv(LOCATION_CONFIG_ENV, raising=False)
    else:
        monkeypatch.setenv(LOCATION_CONFIG_ENV, before)
    s = rr.run(root, TODAY, max_queries=1, exa=lambda q: (list(SG_HIT), None),
               boards=rr.Boards(reader=lambda a, sl: SG_BOARD.get((a, sl), ([], []))))
    assert s["live"] == 1 and s["cut"]["location"] == 1 and s["queue"]["added"] == 0
    import os
    assert os.environ.get(LOCATION_CONFIG_ENV) == before


def test_no_policy_at_root_refuses_before_any_query(tmp_path, capsys):
    root = _root(tmp_path)
    (root / "data" / "location.yaml").unlink()
    calls = []
    with pytest.raises(rr.LocationPolicyMissing):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert not (root / rr.LAST_RUN_REL).exists()
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "no location policy" in capsys.readouterr().err
    assert not (root / rr.LAST_RUN_REL).exists()


def test_pipeline_bad_bytes_refuses(tmp_path, capsys):
    # RULING Q156 b, same rule as the title filter: an input file in a bad encoding is a
    # refusal (exit 2), never a traceback (exit 1)
    root = _root(tmp_path)
    (root / "data" / "job-pipeline.md").write_bytes(b"| Company |\n|\xff|\n")
    calls = []
    with pytest.raises(rr.PipelineRefused):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "pipeline" in capsys.readouterr().err


def test_goals_bad_bytes_is_no_titles(tmp_path, capsys):
    root = _root(tmp_path)
    (root / "data" / "goals.md").write_bytes(b"- **Family A \xff** Project Coordinator\n")
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 1
    assert "no Family A/B titles" in capsys.readouterr().err


def test_newsletter_scope_names_unparsed_lines_apart(tmp_path):
    # Fable 2735.F4: a line that is not a role never reached a board, so the scope line
    # counts it apart from "no matching posting"
    root = _root(tmp_path)
    (root / "inbox").mkdir()
    (root / "inbox" / "20261209-1-alirohdejobs-edition-281-ali-rohde-jobs.md").write_text(
        EDITION + "Mastodon. [ https://substack.com/redirect/3 ]\n", encoding="utf-8")
    out = rr.newsletter_roles(root, {"last_alirohde_edition": 0},
                              rr.Boards(reader=_reader), {"B": ["project coordinator"]})
    summ = out["summary"]
    assert (summ["role_strings"], summ["resolved"], summ["unparsed"]) == (3, 1, 1)
    assert summ["unresolved"] == 2
    assert "not a role line (no title, company and context) 1" in summ["strings_scope"]
    assert "no matching posting on an Ashby, Greenhouse or Lever board 1" in summ["strings_scope"]


# ----------------------------------------------------------------------------- round 5 (RULING Q159 a)
# The five refusal and error paths of round 4: each bad input refuses (exit 2) before any
# Exa query, and an Exa client crash is a failed query, never an empty success.

# Codex r4 F1 and Fable r4 F3: a non-list or empty excludes value, or an item that
# normalizes to nothing (punctuation only), refuses instead of changing the filter.
LANE_REFUSE_R5 = [
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: 7\n", id="excludes-number"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: notalist\n",
                 id="excludes-string"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: {a: b}\n",
                 id="excludes-mapping"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes:\n", id="excludes-left-empty"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: []\n", id="excludes-empty-list"),
    pytest.param("x-lane-filters: ['-']\n", id="filter-hyphen"),
    pytest.param("x-lane-filters: [project coordinator, '...']\n", id="filter-dots"),
    pytest.param("x-lane-filters: ['/ ,']\n", id="filter-mixed-punct"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: [intern, '--']\n",
                 id="exclude-dashes"),
    pytest.param("x-lane-filters: [project coordinator]\nx-lane-excludes: ['—']\n",
                 id="exclude-em-dash"),
]


@pytest.mark.parametrize("content", LANE_REFUSE_R5)
def test_r5_lane_filter_shapes_refuse_before_any_query(tmp_path, capsys, content):
    root = _root(tmp_path)
    (root / "data" / "scan-targets.yaml").write_text(content, encoding="utf-8")
    calls = []
    with pytest.raises(rr.LaneFiltersRefused):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert not (root / rr.LAST_RUN_REL).exists()
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "title filter" in capsys.readouterr().err


LANE_OK_R5 = [
    pytest.param("x-lane-filters: [project coordinator]\n", (["project coordinator"], []),
                 id="excludes-key-absent"),
    pytest.param("x-lane-filters: [project coordinator, 'R&D ops']\nx-lane-excludes: [intern]\n",
                 (["project coordinator", "R&D ops"], ["intern"]), id="ampersand-is-a-word"),
    pytest.param("x-lane-filters: ['c.o.s.']\nx-lane-excludes: ['- intern -']\n",
                 (["c.o.s."], ["- intern -"]), id="punct-around-letters"),
]


@pytest.mark.parametrize("content,expected", LANE_OK_R5)
def test_r5_lane_filter_shapes_accepted(tmp_path, content, expected):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "scan-targets.yaml").write_text(content, encoding="utf-8")
    assert rr.lane_filters(tmp_path) == expected


# Codex r4 F2: a corrupted output/role-research/last-run.json refuses cleanly (exit 2)
# before any query, instead of a traceback or a silent first run.
LAST_RUN_REFUSE_R5 = [
    pytest.param(b"{not json", id="bad-json"),
    pytest.param(b"[1, 2]", id="not-an-object"),
    pytest.param(b'"x"', id="a-string"),
    pytest.param(b'{"last_success": "2026-12-07", "last_alirohde_edition": "x"}',
                 id="edition-word"),
    pytest.param(b'{"last_alirohde_edition": 2.5}', id="edition-float"),
    pytest.param(b'{"last_alirohde_edition": -1}', id="edition-negative"),
    pytest.param(b'{"last_alirohde_edition": true}', id="edition-bool"),
    pytest.param(b'{"last_alirohde_edition": "281"}', id="edition-digit-string"),
    pytest.param(b'{"last_success": "garbage"}', id="date-word"),
    pytest.param(b'{"last_success": 20261207}', id="date-number"),
    pytest.param(b'{"last_success": "2026-12-10"}', id="date-after-today"),
    pytest.param(b'{"last_success": "2026-12-07"}\xff', id="bad-bytes"),
]


@pytest.mark.parametrize("content", LAST_RUN_REFUSE_R5)
def test_r5_corrupt_last_run_refuses_before_any_query(tmp_path, capsys, content):
    root = _root(tmp_path)
    lr = root / rr.LAST_RUN_REL
    lr.parent.mkdir(parents=True)
    lr.write_bytes(content)
    calls = []
    with pytest.raises(rr.LastRunRefused):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert lr.read_bytes() == content          # never rewritten over
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "last-run" in capsys.readouterr().err


LAST_RUN_OK_R5 = [
    pytest.param(None, {}, id="absent"),
    pytest.param(b"{}", {}, id="empty-object"),
    pytest.param(b'{"last_success": "2026-12-07", "last_alirohde_edition": 281}',
                 {"last_success": "2026-12-07", "last_alirohde_edition": 281}, id="both"),
    pytest.param(b'{"last_alirohde_edition": 0}', {"last_alirohde_edition": 0}, id="edition-zero"),
    pytest.param(b'{"last_success": "2026-12-09"}', {"last_success": "2026-12-09"}, id="today"),
]


@pytest.mark.parametrize("content,expected", LAST_RUN_OK_R5)
def test_r5_last_run_accepted(tmp_path, content, expected):
    if content is not None:
        (tmp_path / rr.LAST_RUN_REL).parent.mkdir(parents=True)
        (tmp_path / rr.LAST_RUN_REL).write_bytes(content)
    assert rr.read_last_run(tmp_path, TODAY) == expected


# Fable r4 F2: a malformed data/location.yaml refuses before any query (the scan catches
# company_scorer.LocationConfigError; the research job let it crash after the queries).
LOCATION_REFUSE_R5 = [
    pytest.param("home: [unclosed\n", id="bad-yaml"),
    pytest.param("- a\n- list\n", id="not-a-mapping"),
    pytest.param("nearby: [Oakland]\n", id="no-home"),
    pytest.param("home:\n  terms: [San Francisco]\nhomme: x\n", id="unknown-key"),
    pytest.param("home:\n  terms: [San Francisco]\nremote: maybe\n", id="bad-remote"),
    pytest.param("home:\n  terms: ['']\n", id="blank-term"),
]


@pytest.mark.parametrize("content", LOCATION_REFUSE_R5)
def test_r5_malformed_location_refuses_before_any_query(tmp_path, capsys, content):
    root = _root(tmp_path)
    (root / "data" / "location.yaml").write_text(content, encoding="utf-8")
    calls = []
    with pytest.raises(rr.LocationPolicyMissing):
        rr.run(root, TODAY, exa=lambda q: calls.append(q) or ([], None),
               boards=rr.Boards(reader=_reader))
    assert calls == []
    assert not scanner.role_queue_path(root).exists()
    assert not (root / rr.LAST_RUN_REL).exists()
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root)]) == 2
    assert "location" in capsys.readouterr().err


def test_r5_location_bad_bytes_refuses(tmp_path):
    root = _root(tmp_path)
    (root / "data" / "location.yaml").write_bytes(b"home:\n  terms: [San Francisco\xff]\n")
    with pytest.raises(rr.LocationPolicyMissing):
        rr.location_policy(root)


# Fable r4 F4: exa_search.py exiting nonzero, or printing nothing or not an object, is a
# failed query (error string), never ([], None); the window then does not advance.
class _ProcRC:
    def __init__(self, out, rc, err=""):
        self.stdout, self.returncode, self.stderr = out, rc, err


EXA_FAIL_R5 = [
    pytest.param("", 1, "Traceback ...\nImportError: x", "exit 1", id="crash-no-stdout"),
    pytest.param("", 0, "", "no JSON", id="exit-0-empty"),
    pytest.param("   \n", 0, "", "no JSON", id="exit-0-blank"),
    pytest.param('{"results": [{"url": "u"}], "error": null}', 1, "", "exit 1",
                 id="exit-1-with-results"),
    pytest.param("[1]", 0, "", "not a JSON object", id="json-list"),
    pytest.param("null", 0, "", "not a JSON object", id="json-null"),
    pytest.param('{"results": "x", "error": null}', 0, "", "results", id="results-not-list"),
    pytest.param('{"error": null}', 0, "", "results", id="no-results-key"),
    pytest.param('{"results": null, "error": null}', 0, "", "results", id="results-null"),
    pytest.param('{"results": [{"url": "u"}, "x"], "error": null}', 0, "", "results",
                 id="an-entry-that-is-no-object"),
    pytest.param("", -9, "", "exit -9", id="killed"),
]


@pytest.mark.parametrize("out,rc,err,word", EXA_FAIL_R5)
def test_r5_exa_crash_is_a_failure(monkeypatch, out, rc, err, word):
    monkeypatch.setattr(rr.subprocess, "run", lambda cmd, **kw: _ProcRC(out, rc, err))
    results, e = rr.run_exa({"query": "q", "days": 1, "domains": []}, 5, REPO)
    assert results == [] and e and word in e


def test_r5_exa_crash_names_stderr_last_line(monkeypatch):
    monkeypatch.setattr(rr.subprocess, "run",
                        lambda cmd, **kw: _ProcRC("", 1, "Traceback ...\nImportError: no x\n"))
    _, e = rr.run_exa({"query": "q", "days": 1, "domains": []}, 5, REPO)
    assert e.endswith("JSONDecodeError: ImportError: no x")


@pytest.mark.parametrize("out,moves", [
    ('{"results": [], "error": null}', True),       # a true zero: the days were searched
    ('{"error": null}', False), ('{"results": [null], "error": null}', False)])
def test_only_an_answer_with_a_list_of_results_moves_the_window(tmp_path, monkeypatch, out, moves):
    root = _root(tmp_path)
    monkeypatch.setattr(rr.subprocess, "run", lambda cmd, **kw: _ProcRC(out, 0))
    s = rr.run(root, TODAY, boards=rr.Boards(reader=_reader))
    assert s["last_run_written"] is moves and (root / rr.LAST_RUN_REL).exists() is moves
    assert s["queries_failed"] == (0 if moves else s["queries_run"])


def test_r5_exa_crash_keeps_window_and_exits_nonzero(tmp_path, monkeypatch, capsys):
    root = _root(tmp_path)
    monkeypatch.setattr(rr.subprocess, "run", lambda cmd, **kw: _ProcRC("", 1, "boom"))
    assert rr.main(["--today", "2026-12-09", "--repo-root", str(root), "--max-queries", "2"]) == 1
    assert not (root / rr.LAST_RUN_REL).exists()
    assert "Exa queries failed" in capsys.readouterr().err
