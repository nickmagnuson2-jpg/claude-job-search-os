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

- **Family A, x:** deployment strategist, solutions lead, partner manager, ops lead. Building with the customer.
- **Family B, y:** an early chief of staff, BizOps, or strategy and operations role (note, was "x"). Building internally.
"""
TODAY = date(2026, 12, 9)


# ----------------------------------------------------------------------------- titles

TITLE_CASES = [
    pytest.param(GOALS, {"A": ["deployment strategist", "solutions lead", "partner manager",
                               "ops lead"],
                         "B": ["chief of staff", "BizOps", "strategy and operations"]},
                 id="both-families"),
    pytest.param("- **Family A, x:** Deployment Lead.", {"A": ["Deployment Lead"]}, id="one-family"),
    pytest.param("no family lines here", {}, id="none"),
    pytest.param("- **Family A, x:** a Chief of Staff (to the CEO), or an Outcomes Lead",
                 {"A": ["Chief of Staff", "Outcomes Lead"]}, id="parenthetical-and-articles"),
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
    pytest.param("https://www.ycombinator.com/companies/acme/jobs/77-chief-of-staff",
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
    pytest.param("Chief of Staff at Acme | Y Combinator", None, ("Chief of Staff", "Acme"), id="yc-form"),
    pytest.param("Chief of Staff at Acme • San Francisco", None, ("Chief of Staff", "Acme"), id="bullet"),
    pytest.param("Acme - Chief of Staff", "lever", ("Chief of Staff", "Acme"), id="lever-form"),
    pytest.param("Acme - Chief of Staff", "ashby", ("", ""), id="dash-not-lever-unresolved"),
    pytest.param("Deployment Strategist", None, ("", ""), id="bare-title-unresolved"),
    pytest.param("", None, ("", ""), id="empty"),
]


@pytest.mark.parametrize("text,ats,expected", RESULT_TITLE_CASES)
def test_split_result_title(text, ats, expected):
    assert rr.split_result_title(text, ats) == expected


ROLE_STRING_CASES = [
    pytest.param("Chief of Staff, Northwind (Developer Tools, Seed, backed by Example Ventures), SF",
                 ("Chief of Staff", "Northwind"), id="normal"),
    pytest.param("Federal Chief of Staff, Acme (Telecom, Series C), : Springfield, VA",
                 ("Federal Chief of Staff", "Acme"), id="colon-location"),
    pytest.param("Chief of Staff", ("", ""), id="no-company"),
    pytest.param("", ("", ""), id="empty"),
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

def _root(tmp_path: Path, pipeline: str = "") -> Path:
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "tools").mkdir()
    (root / "data" / "goals.md").write_text(GOALS, encoding="utf-8")
    (root / "data" / "scan-targets.yaml").write_text(
        "x-lane-filters: [chief of staff, deployment strategist]\nx-lane-excludes: [intern]\n",
        encoding="utf-8")
    (root / "data" / "job-pipeline.md").write_text(pipeline, encoding="utf-8")
    return root


BOARD = {
    ("ashby", "acme"): ([{"title": "Deployment Strategist", "url": "https://jobs.ashbyhq.com/acme/p1",
                          "location": "Singapore", "secondary_locations": ["San Francisco"],
                          "compensation_summary": "$180K", "published_at": "2026-12-01"},
                         {"title": "Software Engineer", "url": "https://jobs.ashbyhq.com/acme/p9",
                          "location": "San Francisco"}], []),
    ("ashby", "deadco"): ([], [{"reason": "HTTP 404"}]),
    ("lever", "beta"): ([{"title": "Chief of Staff", "url": "https://jobs.lever.co/beta/u1",
                          "location": "London"}], []),
    ("ashby", "northwind"): ([{"title": "Chief of Staff", "url": "https://jobs.ashbyhq.com/northwind/r1",
                            "location": "San Francisco"}], []),
}


def _reader(ats, slug):
    return BOARD.get((ats, slug.lower()), ([], [{"reason": "HTTP 404"}]))


HITS = [
    {"title": "Deployment Strategist @ Acme", "url": "https://jobs.ashbyhq.com/acme/p1"},   # live, secondary SF
    {"title": "Software Engineer @ Acme", "url": "https://jobs.ashbyhq.com/acme/p9"},       # title cut
    {"title": "Deployment Strategist @ Acme", "url": "https://jobs.ashbyhq.com/acme/gone"}, # dead
    {"title": "Chief of Staff @ DeadCo", "url": "https://jobs.ashbyhq.com/deadco/x"},       # fetch failed
    {"title": "Beta - Chief of Staff", "url": "https://jobs.lever.co/beta/u1"},              # location cut
    {"title": "Chief of Staff", "url": "https://jobs.ashbyhq.com/acme/p3"},                 # unresolved
    {"title": "Chief of Staff at Gamma • SF", "url": "https://wellfound.com/jobs/1-cos"},   # other host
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
    assert s["conservation_ok"] is True and s["last_run_written"] is True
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
    last = json.loads((root / rr.LAST_RUN_REL).read_text())
    assert last["last_success"] == "2026-12-09"


def test_second_run_proposes_nothing_again(tmp_path):
    root = _root(tmp_path)
    _run(root, max_queries=1)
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
    assert s["pipeline_check_error"] is None
    queued = {r["url"]: r for r in _queue(root)["new"]}
    gamma = "https://wellfound.com/jobs/1-cos"
    if cut:
        assert s["cut"][cut] == 1 and gamma not in queued
    else:
        assert gamma in queued and queued[gamma].get("possible_match") == possible


def test_unreadable_pipeline_is_reported(tmp_path):
    root = _root(tmp_path)          # empty job-pipeline.md
    s, _ = _run(root, max_queries=1)
    assert s["pipeline_check_error"] and "empty" in s["pipeline_check_error"]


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
           "Chief of Staff, Northwind (Developer Tools, Seed), SF [ https://substack.com/redirect/1 ]\n"
           "Chief of Staff, Unknownco (Fintech), NYC [ https://substack.com/redirect/2 ]\n")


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
                              rr.Boards(reader=_reader), {"B": ["chief of staff"]})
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
    s, _ = _run(root, max_queries=1)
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
