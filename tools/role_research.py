#!/usr/bin/env python3
"""role_research.py - the nightly research job: find in-lane roles outside the scan list
and put each one, with its source, in the one role queue /standup reads.

S2 of swarm 120926b (role-research-1209). The 2026-11-21 role-research method
(output/overnight-112126/brief.md:93-103, brief-2.md:18-34), made deterministic:

  1. Queries: the Family A and B titles of data/goals.md, read at run time, one query per
     title per site group (ATS domains; YC and Work at a Startup; Wellfound; VC boards),
     through tools/exa_search.py (the repo's one Exa client) over the run's window.
  2. Live check: an Ashby, Greenhouse, Lever or YC posting is confirmed on its board
     through the repo parsers; any other host is kept with `api_confirmed: false`.
  3. Gates, before anything else: the scan's title gate (scan-targets.yaml lane
     filters), the scan's location gate (scanner.location_ok: primary or any secondary
     location), pipeline history (pipeline_history.history) and pipeline company names
     (pipeline_reconcile.resolve). The score only ranks; it never cuts.
  4. Newsletters: new Ali Rohde Jobs editions in inbox/, each role string resolved to a
     posting through the same parsers; a string with no posting URL is counted, not queued.
  5. Survivors go through scanner.add_found_roles, which shares the scan's seen-set, so
     no role is proposed twice across sources.

Window: 30 days on the first run, then the days since the last successful run
(output/role-research/last-run.json); --days overrides it. No Exa cap (owner, 2026-12-09
15:41); --max-queries bounds one run for scratch use.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/role_research.py --today YYYY-MM-DD
      [--repo-root DIR] [--days N] [--max-queries N] [--num N]

Every queue, seen-set and last-run path resolves under --repo-root. Prints one JSON
summary with every count. Exit 0 when the run completed (a failed Exa query is counted,
printed as "failed F of T tried", and keeps the window from advancing); 1 when every Exa
query failed or goals.md gave no Family A/B titles; 2 on a usage error, a missing location policy, an unreadable pipeline or no title
filter in data/scan-targets.yaml (each refused before any Exa query, writing nothing). The window advances only when
every planned query ran without error: a --max-queries run never moves it.
A role with no known location is queued as "location unverified", never passed silently.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from itertools import dropwhile
from pathlib import Path
from urllib.parse import urlsplit

_TOOLS = Path(__file__).resolve().parent
_REPO = _TOOLS.parent
for p in (str(_REPO), str(_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from count_report import format_line  # noqa: E402 -- every printed count states its reach

FIRST_RUN_DAYS = 30
LAST_RUN_REL = Path("output") / "role-research" / "last-run.json"
LOCATION_REL = Path("data") / "location.yaml"


UNVERIFIED_LOCATION = "location unverified"


class PipelineRefused(Exception):
    """data/job-pipeline.md cannot be read or parsed (pipeline_reconcile.load_rows).
    Without it the pipeline-company and history gates would pass every role, so the run
    refuses before any Exa query and writes nothing (never fails open)."""


class LaneFiltersRefused(Exception):
    """data/scan-targets.yaml is missing, unreadable, malformed or has no x-lane-filters
    list. scanner.title_cut_reason reads empty includes as "no title filter", so the run
    refuses before any Exa query instead of queueing every title (Fable r2 F1)."""


class LocationPolicyMissing(Exception):
    """The repo root has no data/location.yaml. With no policy every location passes
    (company_scorer.location_band), so the run refuses instead of queueing roles the
    owner cannot take."""


class LastRunRefused(Exception):
    """output/role-research/last-run.json exists but is not the object write_last_run
    writes. Reading it as a first run would re-search 30 days and re-read every edition;
    a bad edition number crashed the run after its queries (Codex r4 F2). So it refuses."""


def location_policy(repo_root: Path) -> Path:
    """The run's location policy: <repo_root>/data/location.yaml, never the one beside
    the code. company_scorer reads $JOBSEARCH_LOCATION_CONFIG, else its own checkout's
    file, so a run from a worktree (which has none) passed every location. The file is
    loaded here, so a malformed one refuses before any Exa query (Fable r4 F2)."""
    from tools.career_scanner.company_scorer import LocationConfigError, load_policy
    path = repo_root / LOCATION_REL
    if not path.is_file():
        raise LocationPolicyMissing(f"no location policy at {path}: the run would pass every "
                                    "location, so it stops (copy examples/data/location.yaml "
                                    "there and edit it)")
    try:
        load_policy(path)
    except LocationConfigError as e:
        raise LocationPolicyMissing(f"refusing: malformed location policy: {e}") from e
    return path
NEWSLETTER = "Ali Rohde Jobs"

# The site groups of the 2026-11-21 method, each with the source label its roles carry.
SITE_GROUPS = (
    ("research: exa ats", ("jobs.ashbyhq.com", "boards.greenhouse.io",
                           "job-boards.greenhouse.io", "jobs.lever.co", "apply.workable.com",
                           "jobs.gem.com", "ats.rippling.com")),
    ("research: yc", ("ycombinator.com", "workatastartup.com")),
    ("research: wellfound", ("wellfound.com",)),
    ("research: vc board", ("jobs.sequoiacap.com", "jobs.a16z.com", "jobs.greylock.com",
                            "jobs.generalcatalyst.com", "jobs.accel.com", "jobs.firstround.com")),
)

_FAMILY_LINE = re.compile(r"^\s*-\s*\*\*Family\s+([AB])\b[^*]*\*\*\s*(.*)$")
_LEAD_WORDS = {"a", "an", "the", "early", "or", "and"}


# ----------------------------------------------------------------------------- titles

def family_titles(goals_text: str) -> dict[str, list[str]]:
    """The titles on goals.md's `**Family A ...:**` and `**Family B ...:**` lines.

    Each line's list runs to its first sentence end; parentheticals are dropped; items
    split on commas and "or"; leading articles and "early" are dropped, and an item that
    ends in "role ..." keeps only what precedes "role"."""
    out: dict[str, list[str]] = {}
    for line in goals_text.splitlines():
        m = _FAMILY_LINE.match(line)
        if not m:
            continue
        body = re.sub(r"\([^)]*\)", "", m.group(2))
        body = re.split(r"\.(?:\s|$)", body, maxsplit=1)[0]
        titles = []
        for item in re.split(r",|\bor\b", body):
            words = list(dropwhile(lambda w: w.lower() in _LEAD_WORDS, item.split()))
            if "role" in [w.lower() for w in words]:
                words = words[:[w.lower() for w in words].index("role")]
            t = " ".join(words).strip()
            if t and t.lower() not in {x.lower() for x in titles}:
                titles.append(t)
        out.setdefault(m.group(1), titles)
    return out


def build_queries(titles: dict[str, list[str]], days: int) -> list[dict]:
    """One query per title per site group, group-major (the ATS group runs first)."""
    qs = []
    for source, domains in SITE_GROUPS:
        for fam in sorted(titles):
            for t in titles[fam]:
                qs.append({"source": source, "family": fam, "title": t,
                           "query": f"{t} job San Francisco", "domains": list(domains),
                           "days": days})
    return qs


def family_match(title: str, titles: dict[str, list[str]], default: str = "") -> str:
    from tools.career_scanner.scanner import normalize_title
    norm = normalize_title(title)
    for fam in sorted(titles):
        if any(normalize_title(t) and normalize_title(t) in norm for t in titles[fam]):
            return fam
    return default


# ----------------------------------------------------------------------------- exa

def run_exa(q: dict, num: int, repo_root: Path) -> tuple[list[dict], str | None]:
    """One Exa search through tools/exa_search.py. Returns (results, error)."""
    cmd = [sys.executable, str(_TOOLS / "exa_search.py"), q["query"], "--num", str(num),
           "--days", str(q["days"]), "--snippet-chars", "300",
           "--include-domains", ",".join(q["domains"])]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                           env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.SubprocessError) as e:
        return [], f"{type(e).__name__}: {e}"
    # exa_search.py prints one JSON object and exits 0, or prints {"error": ...} and exits
    # 1. Anything else (a crash before its JSON, an empty stdout) is a failed query, never
    # an empty success, so the window does not advance over it (Fable r4 F4).
    if r.returncode != 0 and not (r.stdout or "").strip():
        tail = (r.stderr or "").strip().splitlines()[-1:] or [""]
        return [], f"exa_search.py exit {r.returncode} with no JSON: {tail[0][:200]}"
    try:
        payload = json.loads(r.stdout)
    except ValueError as e:
        return [], f"exa_search.py printed no JSON (exit {r.returncode}): {type(e).__name__}"
    if not isinstance(payload, dict):
        return [], f"exa_search.py output is not a JSON object (exit {r.returncode})"
    if payload.get("error"):
        return [], str(payload["error"])
    if r.returncode != 0:
        return [], f"exa_search.py exit {r.returncode} with no error message"
    results = payload.get("results", [])
    if not isinstance(results, list):
        return [], "exa_search.py results is not a list"
    return results, None


# ----------------------------------------------------------------------------- URLs

def norm_url(url: str) -> str:
    s = urlsplit((url or "").strip())
    path = s.path.rstrip("/")
    if path.endswith("/application"):
        path = path[: -len("/application")]
    return f"{s.netloc.lower()}{path}".lower()


def classify_url(url: str) -> dict | None:
    """{ats, slug, posting_id} for a posting the repo parsers can read, else None."""
    s = urlsplit((url or "").strip())
    host = s.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    seg = [x for x in s.path.split("/") if x]
    if host == "jobs.ashbyhq.com" and len(seg) >= 2:
        return {"ats": "ashby", "slug": seg[0], "posting_id": seg[1]}
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and len(seg) >= 3 \
            and seg[1] == "jobs":
        return {"ats": "greenhouse", "slug": seg[0], "posting_id": seg[2]}
    if host == "jobs.lever.co" and len(seg) >= 2:
        return {"ats": "lever", "slug": seg[0], "posting_id": seg[1]}
    if host == "ycombinator.com" and len(seg) >= 4 and seg[0] == "companies" \
            and seg[2] == "jobs":
        return {"ats": "yc", "slug": seg[1], "posting_id": seg[3].split("-")[0]}
    return None


def split_result_title(text: str, ats: str | None = None) -> tuple[str, str]:
    """(posting title, company display name) from a search result's page title, or
    ("", "") when the shape is not one of the known ones. Never guesses a company."""
    t = re.split(r"\s+[|•·]\s+", (text or "").strip())[0].strip()
    for rx, ti, ci in ((r"^Job Application for (.+?) at (.+)$", 1, 2),
                       (r"^(.+?) @ (.+)$", 1, 2),
                       (r"^(.+) at (.+)$", 1, 2)):
        m = re.match(rx, t)
        if m:
            return m.group(ti).strip(), m.group(ci).strip()
    if ats == "lever":
        m = re.match(r"^(.+?) - (.+)$", t)
        if m:
            return m.group(2).strip(), m.group(1).strip()
    return "", ""


# ----------------------------------------------------------------------------- boards

class Boards:
    """Reads each board once per run through the repo parsers. `reader(ats, slug)`
    returns (roles, errors); injectable for tests."""

    def __init__(self, reader=None):
        self.reader = reader or _read_board
        self.cache: dict = {}

    def get(self, ats: str, slug: str) -> tuple[list[dict], list[dict]]:
        k = (ats, slug.lower())
        if k not in self.cache:
            self.cache[k] = self.reader(ats, slug)
        return self.cache[k]


def _read_board(ats: str, slug: str) -> tuple[list[dict], list[dict]]:
    if ats == "yc":
        from tools.career_scanner.yc import fetch_yc_detailed
        errors: list = []
        try:
            roles = fetch_yc_detailed(slug, errors, descriptions=False)
        except Exception as e:  # noqa: BLE001 -- a parser raising past its error channel
            roles, errors = [], [{"reason": f"{type(e).__name__}: {e}"}]
        return roles, errors
    from ats_board import read_board
    return read_board(ats, slug, comp=(ats == "ashby"))


def find_posting(roles: list[dict], url: str, posting_id: str) -> dict | None:
    want = norm_url(url)
    for r in roles:
        if norm_url(r.get("url", "")) == want:
            return r
    if posting_id:
        for r in roles:
            if posting_id.lower() in (r.get("url") or "").lower():
                return r
    return None


def posted_pay(role: dict) -> str:
    return str(role.get("compensation_summary") or role.get("salary_range") or "")


def live_role(hit: dict, ref: dict, company: str, boards: Boards) -> tuple[str, dict | None]:
    """('live', role) | ('dead', None) | ('fetch_failed', None) for a parser host."""
    roles, errors = boards.get(ref["ats"], ref["slug"])
    if errors:
        return "fetch_failed", None
    r = find_posting(roles, hit["url"], ref["posting_id"])
    if r is None:
        return "dead", None
    return "live", {
        "title": r.get("title", ""), "company": company, "url": r.get("url") or hit["url"],
        "board_slug": ref["slug"], "ats": ref["ats"], "location": r.get("location", "") or "",
        "secondary_locations": list(r.get("secondary_locations") or []),
        "posted_pay": posted_pay(r), "published_at": r.get("published_at", "") or "",
        "department": r.get("department", ""), "team": r.get("team", ""),
        "description_plain": r.get("description_plain", ""), "api_confirmed": True}


# ----------------------------------------------------------------------------- newsletter

def raw_editions(inbox: Path) -> dict[int, Path]:
    """Raw Ali Rohde editions in inbox/: alirohde_nudge's own name rules, minus its
    `-triage.md` outputs (find_editions returns those too; filed 2026-12-09 as a next item
    in funnel-intake.md). Raw files are kept 48 h (gmail_fetch.py:1577)."""
    import alirohde_nudge as an
    out: dict[int, Path] = {}
    if not inbox.is_dir():
        return out
    for f in sorted(inbox.glob("*.md")):
        name = f.name.lower()
        if "triage" in name or not an.NAME_RE.search(name):
            continue
        m = an.EDITION_RE.search(name)
        if m:
            ed = int(m.group(1))
            if ed not in out or "full" in name:
                out[ed] = f
    return out


_LEGAL_SUFFIX = re.compile(r"(inc|llc|ltd|corp|co|plc|pbc|gmbh|s\.?a|l\.?p)\.?", re.I)


def _top_level(s: str) -> tuple[list[tuple[int, int]], list[int]]:
    """Parenthetical groups (start, end) and comma positions outside any parenthetical.
    An unclosed group (a truncated line) runs to the end of the string."""
    groups, commas, depth, start = [], [], 0, 0
    for i, ch in enumerate(s):
        if ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                groups.append((start, i + 1))
        elif ch == "," and depth == 0:
            commas.append(i)
    if depth:
        groups.append((start, len(s)))
    return groups, commas


def _clean(field: str) -> str:
    """A field with its parentheticals removed and its spaces collapsed."""
    groups, _ = _top_level(field)
    for a, b in reversed(groups):
        field = field[:a] + " " + field[b:]
    return " ".join(field.split())


def parse_role_string(s: str) -> tuple[str, str]:
    """(title, company) from an edition line 'Title, Company (context), Location'.

    The "(context)" is the LAST parenthetical that is followed by a comma (the
    location), or, on a line with none, the parenthetical that ends it, so a title's own parenthetical ("Chief of Staff,
    Growth (B2B), Co (...)") and a location's ("SF/ Remote (US)") are never taken for
    it. The company is the comma field just before the context, counting only commas
    outside parentheticals; when that field is a legal suffix alone ("Inc.", "LLC")
    it keeps the field before it ("Acme, Inc."). The title is every field before the
    company, parentheticals removed. A line with no context after a comma field (the
    newsletter's prose and link lines) is not a role: ("", "")."""
    s = s or ""
    groups, commas = _top_level(s)
    before_comma = [g for g in groups if s[g[1]:].lstrip().startswith(",")]
    at_end = [g for g in groups if not s[g[1]:].strip()]
    ctx = (before_comma or at_end or [None])[-1]
    if ctx is None:
        return ("", "")
    bounds = [-1] + [c for c in commas if c < ctx[0]] + [ctx[0]]
    fields = [s[bounds[i] + 1:bounds[i + 1]] for i in range(len(bounds) - 1)]
    title_fields, company_fields = fields[:-1], fields[-1:]
    if len(title_fields) > 1 and _LEGAL_SUFFIX.fullmatch(_clean(company_fields[0])):
        company_fields.insert(0, title_fields.pop())
    title = ", ".join(f for f in map(_clean, title_fields) if f)
    company = ", ".join(f for f in map(_clean, company_fields) if f)
    return (title, company) if title and company else ("", "")


def slug_candidates(company: str) -> list[str]:
    base = re.sub(r"[^a-z0-9 ]", "", (company or "").lower()).split()
    if not base:
        return []
    out = ["".join(base), "-".join(base)]
    return list(dict.fromkeys(out))


def resolve_newsletter_role(title: str, company: str, boards: Boards) -> dict | None:
    from tools.career_scanner.scanner import normalize_title
    want = normalize_title(title)
    if not want:
        return None
    for slug in slug_candidates(company):
        for ats in ("ashby", "greenhouse", "lever"):
            roles, errors = boards.get(ats, slug)
            if errors:
                continue
            for r in roles:
                if normalize_title(r.get("title", "")) == want and r.get("url"):
                    return {"title": r["title"], "company": company, "url": r["url"],
                            "board_slug": slug, "ats": ats,
                            "location": r.get("location", "") or "",
                            "secondary_locations": list(r.get("secondary_locations") or []),
                            "posted_pay": posted_pay(r),
                            "published_at": r.get("published_at", "") or "",
                            "department": r.get("department", ""), "team": r.get("team", ""),
                            "description_plain": r.get("description_plain", ""),
                            "api_confirmed": True}
    return None


# ----------------------------------------------------------------------------- gates

def lane_filters(repo_root: Path) -> tuple[list, list]:
    """(includes, excludes) from data/scan-targets.yaml. Raises LaneFiltersRefused when
    there is no non-empty x-lane-filters list: without it every title would pass."""
    import yaml
    from tools.career_scanner.scanner import normalize_title
    path = repo_root / "data" / "scan-targets.yaml"
    try:
        y = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise LaneFiltersRefused(f"refusing: no title filter: cannot read {path}: "
                                 f"{type(e).__name__}") from e
    y = y if isinstance(y, dict) else {}
    inc = y.get("x-lane-filters")
    if not isinstance(inc, list) or not inc:
        raise LaneFiltersRefused(f"refusing: no title filter: {path} has no non-empty "
                                 "x-lane-filters list")
    # No excludes key is no excludes; a key present with a non-list or empty value is a
    # broken edit, not an opt-out, so it refuses (Codex r4 F1).
    exc = y.get("x-lane-excludes", [])
    if "x-lane-excludes" in y and (not isinstance(exc, list) or not exc):
        raise LaneFiltersRefused(f"refusing: title filter: {path} x-lane-excludes is present "
                                 "but not a non-empty list")
    # An item that normalizes to nothing (blank, or punctuation only) is found in every
    # title (scanner.title_cut_reason) and a non-string one is skipped there, so either
    # would change the filter silently: refuse (Fable r4 F3).
    for key, items in (("x-lane-filters", inc), ("x-lane-excludes", exc)):
        bad = [x for x in items if not isinstance(x, str) or not normalize_title(x)]
        if bad:
            raise LaneFiltersRefused(f"refusing: title filter: {path} {key} has "
                                     f"{len(bad)} blank, punctuation-only or non-string item(s): {bad!r}")
    return inc, exc


def gate(role: dict, includes: list, excludes: list, past: list) -> str | None:
    """The cut a role takes, or None when it survives: title, then location, then history."""
    from tools.career_scanner.scanner import location_ok, title_cut_reason
    from tools.pipeline_history import history
    if title_cut_reason(role.get("title", ""), includes, excludes):
        return "title"
    if not location_ok(role):
        return "location"
    h = history(role, past)
    role["history"] = h["label"]
    if h["held_back"] or h["already_in_pipeline"]:
        return "pipeline_history"
    return None


def check_pipeline(pipeline_path: Path) -> None:
    """Raise PipelineRefused unless the pipeline reads and parses to at least one row."""
    import pipeline_reconcile as pr
    try:
        pr.load_rows(pipeline_path)
    except (pr.PipelineUnreadable, UnicodeDecodeError) as e:
        raise PipelineRefused(f"refusing: unreadable pipeline: {e}") from e


def drop_pipeline_companies(roles: list[dict], pipeline_path: Path) -> tuple[list, int]:
    """Drop roles whose company is a pipeline company (open or closed), as
    agent_collect.reconcile_candidates does; a near match is kept as possible_match.
    An unreadable pipeline raises PipelineRefused: it never passes every role."""
    if not roles:
        return roles, 0
    import pipeline_reconcile as pr
    try:
        res = pr.resolve([r["company"] for r in roles], pipeline_path)
    except pr.PipelineUnreadable as e:
        raise PipelineRefused(f"refusing: unreadable pipeline: {e}") from e
    known = {e["name"] for st in (pr.STATE_ACTIVE, pr.STATE_TERMINAL, pr.STATE_MIXED)
             for e in res[st]}
    near = {e["name"]: e["candidates"][0]["pipeline_company"] for e in res[pr.STATE_AMBIGUOUS]}
    out = []
    for r in roles:
        if r["company"] in known:
            continue
        if r["company"] in near:
            r["possible_match"] = near[r["company"]]
        out.append(r)
    return out, len(roles) - len(out)


# ----------------------------------------------------------------------------- state

def read_last_run(repo_root: Path, today: date) -> dict:
    """The last-run state, {} when the file does not exist. A file that is not the object
    write_last_run writes (an ISO last_success no later than today, a non-negative integer
    last_alirohde_edition) raises LastRunRefused; it is never rewritten over."""
    path = repo_root / LAST_RUN_REL
    if not path.exists():
        return {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:   # UnicodeDecodeError is a ValueError
        raise LastRunRefused(f"refusing: unreadable last-run state {path}: "
                             f"{type(e).__name__}") from e
    if not isinstance(d, dict):
        raise LastRunRefused(f"refusing: last-run state {path} is not a JSON object")
    if "last_success" in d:
        try:
            prev = date.fromisoformat(d["last_success"]) if isinstance(d["last_success"], str) else None
        except ValueError:
            prev = None
        if prev is None or prev > today:
            raise LastRunRefused(f"refusing: last-run state {path}: last_success "
                                 f"{d['last_success']!r} is not a date on or before {today}")
    ed = d.get("last_alirohde_edition", 0)
    if type(ed) is not int or ed < 0:
        raise LastRunRefused(f"refusing: last-run state {path}: last_alirohde_edition "
                             f"{ed!r} is not a non-negative integer")
    return d


def window_days(last: dict, today: date, override: int | None) -> tuple[int, str]:
    if override is not None:
        return override, "--days"
    try:
        prev = date.fromisoformat(str(last.get("last_success", "")))
    except ValueError:
        return FIRST_RUN_DAYS, "first run"
    return max(1, (today - prev).days), f"since last successful run {prev.isoformat()}"


def write_last_run(repo_root: Path, data: dict) -> None:
    import os
    import tempfile
    path = repo_root / LAST_RUN_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- run

def run(repo_root: Path, today: date, days: int | None = None, max_queries: int | None = None,
        num: int = 10, exa=None, boards: Boards | None = None) -> dict:
    """One research run. The location policy is <repo_root>/data/location.yaml, set for the
    run and restored after; a root without one refuses (LocationPolicyMissing)."""
    import os
    from tools.career_scanner.company_scorer import LOCATION_CONFIG_ENV
    policy = location_policy(repo_root)  # before any Exa query: a refusal spends nothing
    check_pipeline(repo_root / "data" / "job-pipeline.md")
    lane_filters(repo_root)
    read_last_run(repo_root, today)
    prior = os.environ.get(LOCATION_CONFIG_ENV)
    os.environ[LOCATION_CONFIG_ENV] = str(policy)
    try:
        return _run(repo_root, today, days, max_queries, num, exa, boards)
    finally:
        if prior is None:
            os.environ.pop(LOCATION_CONFIG_ENV, None)
        else:
            os.environ[LOCATION_CONFIG_ENV] = prior


def _run(repo_root: Path, today: date, days: int | None, max_queries: int | None, num: int,
         exa, boards: Boards | None) -> dict:
    from tools.career_scanner import scanner
    from tools.career_scanner.scorer import load_scoring_context
    from tools.pipeline_history import load_history

    exa = exa or (lambda q: run_exa(q, num, repo_root))
    boards = boards or Boards()
    last = read_last_run(repo_root, today)
    win, win_src = window_days(last, today, days)
    try:
        goals = (repo_root / "data" / "goals.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        goals = ""
    titles = family_titles(goals)
    queries = build_queries(titles, win)
    planned = len(queries)
    if max_queries is not None:
        queries = queries[:max(0, max_queries)]

    s = {"today": today.isoformat(), "window_days": win, "window_source": win_src,
         "titles": titles, "queries_planned": planned, "queries_run": 0,
         "queries_failed": 0, "query_errors": [], "results": 0, "unique_postings": 0,
         "by_source": {}, "parser_host": 0, "other_host": 0, "unresolved_company": 0,
         "live": 0, "dead": 0, "fetch_failed": 0,
         "cut": {"title": 0, "location": 0, "pipeline_history": 0, "pipeline_company": 0},
         "location_unverified": 0, "to_queue": 0}
    if not titles:
        s["query_errors"].append("no Family A/B titles found in data/goals.md")

    found: list[dict] = []
    seen_urls: set = set()
    for q in queries:
        results, err = exa(q)
        s["queries_run"] += 1
        if err:
            s["queries_failed"] += 1
            s["query_errors"].append(f"{q['source']} / {q['title']}: {err}")
            continue
        s["results"] += len(results)
        for hit in results:
            url = (hit.get("url") or "").strip()
            key = norm_url(url)
            if not url or key in seen_urls:
                continue
            seen_urls.add(key)
            s["unique_postings"] += 1
            s["by_source"][q["source"]] = s["by_source"].get(q["source"], 0) + 1
            ref = classify_url(url)
            ptitle, company = split_result_title(hit.get("title", ""), ref and ref["ats"])
            if not company:
                s["unresolved_company"] += 1
                continue
            if ref:
                s["parser_host"] += 1
                state, role = live_role({"url": url}, ref, company, boards)
                s[state] += 1
                if role is None:
                    continue
            else:
                s["other_host"] += 1
                role = {"title": ptitle, "company": company, "url": url, "location": "",
                        "secondary_locations": [], "api_confirmed": False,
                        "published_at": hit.get("published") or ""}
            role["source"] = q["source"]
            role["family_match"] = family_match(role["title"], titles, q["family"])
            found.append(role)

    news = newsletter_roles(repo_root, last, boards, titles)
    s["newsletter"] = news["summary"]
    found.extend(news["roles"])

    includes, excludes = lane_filters(repo_root)
    s["lane_filters"] = {"includes": len(includes), "excludes": len(excludes)}
    past = load_history(repo_root)
    kept = []
    for role in found:
        cut = gate(role, includes, excludes, past)
        if cut:
            s["cut"][cut] += 1
        else:
            kept.append(role)
    kept, dropped = drop_pipeline_companies(kept, repo_root / "data" / "job-pipeline.md")
    s["cut"]["pipeline_company"] = dropped
    for role in kept:   # geo_ok passes an empty location; say so on the row (F1)
        if not str(role.get("location") or "").strip():
            role["location"] = UNVERIFIED_LOCATION
            s["location_unverified"] += 1
    s["to_queue"] = len(kept)

    ctx = load_scoring_context(repo_root, today=today)
    s["queue"] = scanner.add_found_roles(repo_root, kept, scoring_ctx=ctx,
                                         today=today.isoformat())
    s["goals_stale"] = ctx.get("goals_stale")

    # Conservation is format_line's job: it raises ValueError when population != included +
    # excluded, so a posting dropped without being counted fails the run before the window
    # advances (the queue write above has already kept every role that passed).
    s["scope_lines"] = [
        format_line(f"unique postings from {s['queries_run']} of {planned} planned Exa "
                    "queries", s["unique_postings"], s["live"] + s["other_host"],
                    {"company not resolvable from the result title": s["unresolved_company"],
                     "posting gone from its board": s["dead"],
                     "board fetch failed": s["fetch_failed"]}),
        format_line("found roles at the gates (research and newsletter)", len(found),
                    s["to_queue"], {f"cut: {k}": v for k, v in s["cut"].items()}),
        news["summary"]["scope"], news["summary"]["strings_scope"]]
    # The window advances only over days actually searched: every planned query ran.
    ok = s["queries_failed"] == 0 and bool(titles) and s["queries_run"] == planned
    s["last_run_written"] = ok
    if ok:
        state = {"last_success": today.isoformat(),
                 "last_alirohde_edition": max([int(last.get("last_alirohde_edition") or 0)]
                                              + news["summary"]["edition_numbers"])}
        write_last_run(repo_root, state)
    return s


def newsletter_roles(repo_root: Path, last: dict, boards: Boards, titles: dict) -> dict:
    done = int(last.get("last_alirohde_edition") or 0)
    eds = raw_editions(repo_root / "inbox")
    new = {k: v for k, v in eds.items() if k > done}
    summ = {"newsletter": NEWSLETTER, "raw_editions_in_inbox": len(eds),
            "edition_numbers": sorted(new), "editions_read": len(new),
            "role_strings": 0, "resolved": 0, "unresolved": 0, "unparsed": 0,
            "scope": format_line(
                f"raw {NEWSLETTER} editions in inbox/ (raw files are kept 48 h, "
                "gmail_fetch.py:1577, so a window longer than 2 days reads only the "
                "editions still there)", len(eds), len(new),
                {"read on an earlier run": len(eds) - len(new)})}
    roles = []
    import alirohde_nudge as an
    for ed in sorted(new):
        text = new[ed].read_text(encoding="utf-8", errors="replace")
        for line in an.extract_roles(text, limit=200):
            summ["role_strings"] += 1
            title, company = parse_role_string(line)
            role = resolve_newsletter_role(title, company, boards) if company else None
            if role is None:
                summ["unresolved"] += 1
                summ["unparsed"] += 0 if company else 1
                continue
            summ["resolved"] += 1
            role["source"] = f"newsletter: {NEWSLETTER} edition {ed}"
            role["family_match"] = family_match(role["title"], titles)
            roles.append(role)
    summ["strings_scope"] = format_line(
        f"role strings in the {len(new)} edition(s) read", summ["role_strings"],
        summ["resolved"], {"not a role line (no title, company and context)": summ["unparsed"],
                           "no matching posting on an Ashby, Greenhouse or Lever board":
                           summ["unresolved"] - summ["unparsed"]})
    return {"roles": roles, "summary": summ}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--today", required=True, help="YYYY-MM-DD")
    p.add_argument("--repo-root", default=str(_REPO))
    p.add_argument("--days", type=int, default=None)
    p.add_argument("--max-queries", type=int, default=None)
    p.add_argument("--num", type=int, default=10, help="results per Exa query (max 25)")
    a = p.parse_args(argv)
    try:
        today = date.fromisoformat(a.today)
    except ValueError:
        print(f"--today is not YYYY-MM-DD: {a.today}", file=sys.stderr)
        return 2
    if a.days is not None and a.days < 1:
        print("--days must be at least 1", file=sys.stderr)
        return 2
    try:
        summary = run(Path(a.repo_root).resolve(), today, days=a.days,
                      max_queries=a.max_queries, num=a.num)
    except (LocationPolicyMissing, PipelineRefused, LaneFiltersRefused, LastRunRefused) as e:
        print(str(e), file=sys.stderr)
        return 2
    for line in summary.get("scope_lines") or []:
        print(line, file=sys.stderr)
    print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
    ran, failed = summary.get("queries_run", 0), summary.get("queries_failed", 0)
    if summary.get("queries_planned") == 0:
        print("no Family A/B titles in data/goals.md: no Exa query planned, window not "
              "advanced", file=sys.stderr)
        return 1
    if ran and failed == ran:
        print(f"all {ran} Exa queries failed; nothing searched, window not advanced",
              file=sys.stderr)
        return 1
    if failed:
        print(f"Exa queries failed: {failed} of {ran} tried; window not advanced",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
