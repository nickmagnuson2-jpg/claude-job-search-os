"""
scanner.py - Main orchestrator for career page scanning.

Pipeline: load targets -> fetch roles -> score -> dedup -> write inbox.

Functions:
  load_targets(repo_root) - Load active targets from scan-targets.yaml
  fetch_company_roles(target) - Fetch roles for a single company using appropriate parser
  scan_all_targets(repo_root, dry_run) - Full pipeline orchestrator
  format_inbox_entry(roles) - Format scan results as inbox entry text
  write_inbox(repo_root, roles) - Prepend scan results to data/inbox.md

CLI: Use cli.py for command-line invocation.
"""
import contextlib
import re
import json
import sys
import time
import yaml
from datetime import datetime, timezone
from pathlib import Path

# Reach the sibling tools/ package for the shared inbox writer. Must come after
# `from pathlib import Path` — this line referenced Path before it was imported
# and made the module unimportable, which the fixture suite did not catch.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/
import inbox_lock


def load_targets(repo_root: Path) -> list[dict]:
    """Load active, scannable targets from scan-targets.yaml.

    Returns company config dicts that are both active=True (or active not set)
    AND scannable — meaning they declare an `ats`. Entries without one are
    outreach-only targets (seed-stage companies with no job board); they live in
    the same file so the discovery collector dedups against them, but there is
    nothing for the nightly career scan to fetch.

    The `ats` check is load-bearing, not cosmetic: fetch_company_roles defaults a
    missing `ats` to "generic", finds no careers_url, and warns on stderr. Left
    unfiltered that fires once per outreach target on every nightly run.

    Returns empty list if config file is missing.
    """
    config_path = repo_root / "data" / "scan-targets.yaml"
    if not config_path.exists():
        print(f"No scan-targets.yaml found at {config_path}", file=sys.stderr)
        return []
    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    # A valid YAML file of the wrong shape (a list, a string, a number at the top) has no
    # targets: the scan then records "no scannable targets" as a fetch failure, and the
    # drift check exits 2 on it. data.get on a list used to crash the scan (Codex F1 /
    # Grok F3, review r2).
    if not isinstance(data, dict) or not isinstance(data.get("companies"), list):
        return []
    return [c for c in data["companies"] if scannable(c)]


def scannable(c) -> bool:
    """Whether a scan-targets.yaml entry is one the nightly scan fetches: a mapping, active
    (or active unset), with an `ats`. tools/target_drift.py selects with this same function,
    so the drift check and the fetch cannot disagree about which targets exist. An entry
    that is not a mapping is skipped here (it used to crash the scan with AttributeError)
    and makes the drift check exit 2 (Codex F2 / Grok F4, review r1)."""
    return isinstance(c, dict) and bool(c.get("active", True)) and bool(c.get("ats"))


# A title whose ROLE PROPER (the text before the first comma) is an engineering
# seat is never the user's lane. "Forward Deployed Engineer" and "Deployment
# Strategist" are different jobs; the Engineer variant is most of the volume on
# every FDE board. Matching on the head noun rather than the whole string is
# load-bearing: "Pre-Sales Program Lead, Forward Deployed Engineering" is a
# Strategist-shaped seat and a substring test would wrongly drop it.
_ENGINEER_HEAD = re.compile(r"\bengineer(s|ing)?\b", re.IGNORECASE)


# Title normalization (title-gate-1118). The include list matched raw substrings, so every
# spelling variant of an in-lane title was cut: "Strategy and Ops", "Strategy & Ops",
# "Business Operations" all missed "strategy and operations lead" / "business operations lead".
# Both the title and each filter phrase go through the same normalization before comparing.
_DASHES = re.compile(r"[‐-―−]")
_ABBREVIATIONS = (
    (re.compile(r"\bbiz\s*ops\b"), "business operations"),
    (re.compile(r"\bops\b"), "operations"),
    (re.compile(r"\bsr\b"), "senior"),
    (re.compile(r"\bmgr\b"), "manager"),
)


def normalize_title(text: str) -> str:
    """Lowercase; '&' and '+' read as 'and'; punctuation and hyphens become spaces;
    common abbreviations expanded; whitespace collapsed. Idempotent."""
    t = _DASHES.sub("-", text or "").lower()
    t = t.replace("&", " and ").replace("+", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    for pattern, full in _ABBREVIATIONS:
        t = pattern.sub(full, t)
    return " ".join(t.split())


def title_head(title: str) -> str:
    """The role proper: the text before the first comma, ' - ', '(' or ':'. The suffix is
    usually a team, region or product ("Sales Director - Seoul", "Strategy and Operations
    Lead, Sales"), so an out-of-lane word there must not cut the title."""
    t = _DASHES.sub("-", title or "")
    parts = re.split(r",| - |\(|:", t)
    # A head that is only a level ("Manager, Business Development", "Senior Director,
    # Corporate Marketing") names no function; the function is the next segment.
    if len(parts) > 1 and _LEVEL_ONLY.fullmatch(normalize_title(parts[0])) and parts[1].strip():
        return parts[1]
    # A delimiter-leading title (", Sales", "(Sales)") has no head before the delimiter;
    # classify the whole title rather than an empty string.
    return parts[0] if parts[0].strip() else t


_LEVEL_ONLY = re.compile(r"(senior |associate |assistant )?(manager|director|head|lead|vp|"
                         r"vice president|principal|staff)")


# Out-of-lane families (title-gate-1118). The gate now cuts ONLY a title whose head matches
# one of these; everything else goes on to the scorer, which ranks and never hides. Each
# family is a category from the 2026-11-17 hand review of the 454 titles the old include
# list cut (the gitignored calibration file title-cut-review-2026-11-17.json, field `why`).
# Patterns run on normalize_title(title_head(title)). Kept in code because scan-targets.yaml
# changes need the user's ruling; moving the list into the yaml is a decision for him. Second
# pass (2026-11-18, after a live dry run): patterns for labelled not-fit titles that reached
# the scorer at score 4-5 (tech lead, revenue ops / deal desk, paid / SEO / events / comms,
# compliance / security); none cuts a labelled in-lane or old-gate-passed title.
OUT_OF_LANE_FAMILIES = {
    "sales": r"\bsales\b|\bsdr\b|\bbdr\b|\bbusiness development\b|\baccount (executive|director|manager)\b"
             r"|\brvp\b|\bregional (vice president|vp)\b|\benablement\b|\bae\b"
             r"|\brevenue operations\b|\brevops\b|\bdeal desk\b",
    "marketing": r"\bmarketing\b|\bmarketer\b|\bbrand\b|\bcampaign\b|\bpmm\b|\babm\b"
                 r"|\bpaid\b|\bseo\b|\bsem\b|\bevents?\b|\banalyst relations\b|\bcommunications\b"
                 r"|\bpr\b|\bdeveloper (community|relations|advocates?)\b",
    "recruiting": r"\brecruit\w*|\btalent\b|\bsourcer\b",
    "people": r"\bhr\b|\bpeople (business partner|programs|partner)\b|\bhead of people\b",
    "legal/finance/admin": r"\bcounsel\b|\blegal\b|\baccountant\b|\baccounting\b|\bpayroll\b"
                           r"|\bfp and a\b|\bfinancial analyst\b|\bfinance\b|\boffice manager\b"
                           r"|\bexecutive assistant\b|\bfront desk\b|\badministrative\b"
                           r"|\bworkplace\b|\bfacilities\b|\bit (administrator|manager)\b"
                           r"|\bcompliance\b|\bsecurity\b",
    "customer support": r"\bcustomer success\b|\bsupport\b",
    "research/technical": r"\bresearch\w*|\bscientist\b|\btechnical staff\b|\bmachine learning\b"
                          r"|\bml\b|\bdata scien\w*"
                          # Engineering heads without the word "engineer" (1f's check on b8a3ae4a).
                          r"|\btech lead\b|\bsre\b|\btechnical program manager\b",
    "solutions/presales": r"\bsolutions? (architect|consultant|consulting)\b|\bhead of solutions\b",
    "design": r"\bdesigner\b|\bdesign\b",
    "product": r"\bproduct (manager|lead|designer|owner)\b|\bhead of product\b",
}
_FAMILY_RES = {name: re.compile(p) for name, p in OUT_OF_LANE_FAMILIES.items()}


# In-lane functions that outrank a family word in the same head (Codex r1 F1): "Business
# Operations and Sales Lead" names an in-lane function, and the include override misses it
# because the include phrase is no longer contiguous. On the 2026-11-17 labelled set this
# moves 2 of 439 not-fit titles on to the scorer and no in-lane title the other way.
PROTECTED_FUNCTIONS = re.compile(
    r"\bbusiness operations\b|\bstrategy\b|\bgeneral manager\b|\bchief of staff\b"
    r"|\b(special|strategic) projects?\b")


def out_of_lane_family(title: str):
    """The out-of-lane family the title's head belongs to, or None. A head that names a
    PROTECTED_FUNCTIONS function is never in an out-of-lane family."""
    head = normalize_title(title_head(title))
    if PROTECTED_FUNCTIONS.search(head):
        return None
    for name, rx in _FAMILY_RES.items():
        if rx.search(head):
            return name
    return None


def title_cut_reason(title: str, includes: list, excludes: list | None = None,
                     allow_engineer: bool = False):
    """Why the title gate cuts this title, or None when it survives.

    Inverted 2026-11-18 (title-gate-1118; funnel-intake step 2): exclude only clearly
    out-of-lane titles. Order:
      1. engineer head noun (unchanged: raw head before the first comma);
      2. an `excludes` phrase, normalized, anywhere in the title -> cut;
      3. an `includes` phrase, normalized, anywhere in the title -> passes (an in-lane
         phrase outranks a family word: "Sales Strategist" passes, as it did before);
      4. a head in an OUT_OF_LANE_FAMILIES family, unless it names a PROTECTED_FUNCTIONS
         function -> cut;
      5. everything else passes to the scorer.
    Empty `includes` still means "no title filter": steps 3-4 are skipped, so a target
    that never opted into the lane vocabulary keeps the prior contract.
    """
    t = title or ""
    head = t.split(",")[0]
    if not allow_engineer and _ENGINEER_HEAD.search(head):
        return "engineer title"
    norm = normalize_title(t)
    for bad in (excludes or []):
        if normalize_title(bad) in norm:
            return f"title matches role_excludes '{bad}'"
    if not includes:
        return None
    if any(normalize_title(f) in norm for f in includes):
        return None
    family = out_of_lane_family(t)
    if family:
        return f"title in out-of-lane family '{family}'"
    return None


def title_matches(title: str, includes: list, excludes: list | None = None,
                  allow_engineer: bool = False) -> bool:
    """Whether a role title survives the configured title filters (no cut reason)."""
    return title_cut_reason(title, includes, excludes, allow_engineer) is None


# Bands a role passes on; nearby towns are dropped. Remote-only passes only under the
# user's `remote: pass` (data/location.yaml); the default `drop` is the goals.md hard filter.
ROLE_LOCATION_PASS = ("home", "region", "unknown")


def geo_ok(location: str) -> bool:
    """Whether a role's location clears the user's location policy (data/location.yaml).

    Passes home and region; drops a nearby town only, anything outside the policy, and
    remote-only unless the policy says `remote: pass` (the default `drop` matches the owner
    ruling of 2026-11-06). A home office anywhere in a multi-office string passes ("<home>
    or Remote" too). An empty location is NOT dropped: unknown is not the same as
    disqualifying. With no policy file every location is unknown and passes (G2).
    """
    from tools.career_scanner.company_scorer import location_band, remote_passes
    band = location_band(location)
    return band in ROLE_LOCATION_PASS or (band == "remote" and remote_passes())


def location_ok(role: dict) -> bool:
    """The location gate for one role: its primary location or any of its
    `secondary_locations` (Ashby lists extra offices there) passes geo_ok. Reading only
    the primary cut a role whose second office is in the policy (run-evidence.md:68)."""
    if geo_ok(role.get("location", "")):
        return True
    return any(geo_ok(s) for s in (role.get("secondary_locations") or [])
               if isinstance(s, str) and s.strip())


# The boards whose raw count is a count of postings (empty-board-drop-1121).
RAW_COUNT_ATS = ("ashby", "greenhouse", "lever")


def _takes_raw_counts(fetch) -> bool:
    """Whether a fetch function accepts raw_counts. A replacement with the older
    (target, errors, cuts) signature, as in tests, is called without it."""
    import inspect
    try:
        return "raw_counts" in inspect.signature(fetch).parameters
    except (TypeError, ValueError):
        return False


def fetch_company_roles(target: dict, errors: list | None = None,
                        cuts: list | None = None,
                        raw_counts: dict | None = None) -> list[dict]:
    """Fetch roles for a single company using the appropriate parser.

    Dispatches to the correct ATS parser based on target config.
    Overrides company name with display name from config.
    Applies role_filters if specified.

    Args:
        target: Company config dict from scan-targets.yaml
        errors: Optional list. A FETCH FAILURE is appended here as a dict. This is an
            out-parameter rather than a changed return type on purpose: every parser
            returns [] on HTTP error, and callers plus ~8 tests already assert == [] on
            the failure paths. Changing the return type would break them for no gain.
        cuts: Optional list. Each role the title filters or the location gate drop is
            appended as {company, title, location, url, rule, reason} (scan-drops-1106,
            2026-11-06): those drops used to leave no record, so a founding Chief of
            Staff on a lane-filtered board never reached any list.

    Returns:
        List of standardized role dicts. [] means "no matching roles" and says NOTHING
        about whether the board was reachable -- read `errors` for that.

    Why this matters (2026-09-02, found by cross-model review): a dead slug and a
    genuinely empty board produced the identical value, `errors` was declared in
    scan_all_targets and never used, and so a scan in which every board 404'd reported
    total_fetched: 0 as clean success. A check that cannot fail is not a check.
    """
    ats = target.get("ats", "generic")
    slug = target.get("slug", "")
    name = target.get("name", slug)

    # Failures the PARSER catches internally land here and are re-labelled with the
    # company below. Without this channel a 404'd slug and an empty board are the same
    # value, which is how a scan where every board died reported fetch_failures: 0.
    parser_errors: list[dict] = []
    try:
        if ats == "greenhouse":
            from tools.career_scanner.greenhouse import fetch_greenhouse
            roles = fetch_greenhouse(slug, errors=parser_errors)
        elif ats == "lever":
            from tools.career_scanner.lever import fetch_lever
            roles = fetch_lever(slug, errors=parser_errors)
        elif ats == "ashby":
            from tools.career_scanner.ashby import fetch_ashby_detailed
            roles = fetch_ashby_detailed(slug, errors=parser_errors)
        elif ats == "generic":
            from tools.career_scanner.generic import fetch_generic
            careers_url = target.get("careers_url", "")
            if not careers_url:
                print(f"No careers_url for generic target '{name}'", file=sys.stderr)
                if errors is not None:
                    errors.append({"company": name, "ats": ats,
                                   "reason": "generic target has no careers_url"})
                return []
            roles = fetch_generic(careers_url, name, errors=parser_errors)
        else:
            print(f"Unknown ATS '{ats}' for {name}", file=sys.stderr)
            if errors is not None:
                errors.append({"company": name, "ats": ats,
                               "reason": f"unknown ATS '{ats}'"})
            return []
    except Exception as e:
        print(f"Error fetching {name} ({ats}): {e}", file=sys.stderr)
        if errors is not None:
            errors.append({"company": name, "ats": ats,
                           "reason": f"{type(e).__name__}: {e}"})
        return []
    finally:
        # `finally` so a parser that both recorded a failure AND then raised is not
        # silently reduced to the raise alone.
        if errors is not None:
            for pe in parser_errors:
                errors.append({"company": name, "ats": ats,
                               "reason": pe.get("reason", "unspecified parser failure")})

    # The raw posting count, before any title or location cut, for the scan-time empty-
    # board flag (empty-board-drop-1121). Recorded ONLY for an ATS board whose fetch
    # reported no failure: a failed fetch is a fetch failure, never an empty board, and a
    # generic careers page with no parsed links is not a count of postings.
    if raw_counts is not None and ats in RAW_COUNT_ATS and not parser_errors:
        raw_counts[f"{ats}:{slug}"] = len(roles)  # keyed by board, never display name

    # Override company name with display name from config
    for r in roles:
        r["company"] = name

    # A configured board that returns nothing raw is the silent-dead-slug case:
    # every parser returns [] on HTTP error, so a dead slug is indistinguishable
    # from an empty board. Say so loudly instead of reporting a quiet zero.
    if not roles:
        print(f"  WARNING: {name} ({ats}) returned ZERO raw roles - "
              f"verify the slug is still live", file=sys.stderr)
        return []

    # Title filters. Empty role_filters = all roles (unchanged contract).
    filters = target.get("role_filters") or []
    excludes = target.get("role_excludes") or []
    # A filter field that is not a list (a number, a bare string) cannot be applied: a
    # number crashed the scan and a string matched by single letters. The target is a
    # fetch failure, never a silent pass or a crash (Codex F2 / Grok F2, review r3).
    # r4 (Grok F1): a list holding a number or a dangling YAML item (None) crashed on .lower(),
    # so the elements must be strings too.
    for field, value in (("role_filters", filters), ("role_excludes", excludes)):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            if errors is not None:
                errors.append({"company": name, "ats": ats,
                               "reason": f"{field} is not a list of strings in scan-targets.yaml"})
            return []
    allow_eng = bool(target.get("allow_engineer_titles", False))
    from tools.career_scanner.company_scorer import location_band
    geo = target.get("geo_filter", True)
    kept = []
    for r in roles:
        reason, rule = title_cut_reason(r.get("title", ""), filters, excludes, allow_eng), "title_filter"
        # Geography. On by default per the goals.md SF hard filter; a target can opt
        # out with geo_filter: false if it should be watched regardless of location.
        if reason is None and geo and not location_ok(r):
            reason, rule = f"location: {location_band(r.get('location', ''))}", "location"
        if reason is None:
            kept.append(r)
        elif cuts is not None:
            cuts.append({"company": r.get("company") or name, "title": r.get("title", ""),
                         "location": r.get("location", ""), "url": r.get("url", ""),
                         "rule": rule, "reason": reason})
    return kept


def _fact_drift(repo_root: Path, today) -> dict:
    """Stale or banned forms of keyed facts about the owner in copies and artifacts
    (tools/facts.py sweep, KB pilot build 2; wired by kb-drift-1128 from L6's staged diff).
    Rides the queue beside target drift. facts.nightly never raises by contract; this
    wrapper holds the scan to it anyway, because career-scan must always write its queue:
    any failure, including an import error, is recorded as drift, never as clean."""
    try:
        from tools.facts import nightly as fact_sweep
        return fact_sweep(repo_root, today, short=True)
    except Exception as e:  # noqa: BLE001 -- the nightly scan must still write its queue
        return {"drift": True, "problems": [f"fact sweep failed: {type(e).__name__}: {e}"],
                "today": today.isoformat(), "error": f"{type(e).__name__}: {e}"}


def _score_into(role: dict, scoring_ctx: dict) -> None:
    """Set a role's score the one way: score_role on fresh goals, None on stale ones
    (target-drift-1106), and the demo note when ranked on the demo goals file (O7).
    The scan's own roles and the merge's rescore of leftovers both call this."""
    from tools.career_scanner.scorer import score_role
    role["score"] = None if scoring_ctx["goals_stale"] else score_role(role, scoring_ctx)
    if scoring_ctx.get("goals_demo"):
        from tools.career_scanner.scorer import DEMO_NOTE
        role["goals_note"] = DEMO_NOTE


def scan_all_targets(repo_root: Path, dry_run: bool = False, today=None) -> dict:
    """Full pipeline: load targets -> fetch -> score -> dedup -> write the role queue.

    Args:
        repo_root: Path to repository root.
        dry_run: If True, skip writing the role queue and the seen-set.
        today: The date goals.md freshness is judged against (default: the current date).

    Returns:
        Summary dict with keys: total_fetched, new_roles, skipped_dupes,
        companies_scanned, roles (list of scored/deduped role dicts).
    """
    from tools.career_scanner.scorer import load_scoring_context
    from tools.career_scanner.dedup import (
        load_seen, save_seen, split_new_and_standing)
    from tools.career_scanner.dedup import load_closed_entries, tag_previously_closed

    from datetime import date
    from tools.target_drift import nightly as target_drift
    today = today or date.today()
    # goals.md freshness and the target-drift check (target-drift-1106). On stale goals
    # every role is still listed and none is ranked; the drift report rides the queue.
    scoring_ctx = load_scoring_context(repo_root, today=today)
    stale = scoring_ctx["goals_stale"]
    # Whether the revealed-fit overlay is on (115.F3). An unusable spec used to switch it
    # off in silence; it now rides the summary and the queue, and says so on stderr.
    fit_overlay = scoring_ctx.get("fit_overlay")
    from tools.career_scanner.scorer import fit_overlay_warning
    if fit_overlay_warning(fit_overlay):
        print(f"  WARNING: {fit_overlay_warning(fit_overlay)}", file=sys.stderr)
    drift = {**target_drift(repo_root, today), "goals_stale": stale}
    drift["fact_drift"] = _fact_drift(repo_root, today)
    if drift["fact_drift"].get("drift"):
        # A nested key does not set the flag the renderers read (KB synthesis S3).
        drift["drift"] = True

    # The user's location policy (data/location.yaml; owner rulings G1, G2, 2026-11-28),
    # read from the repo being scanned, not from wherever this file lives, as scan_jobs
    # does (review r2 1353 G2/G3: --repo-root from another clone applied this checkout's
    # policy). An explicit $JOBSEARCH_LOCATION_CONFIG still wins.
    import os
    from tools.career_scanner.company_scorer import LOCATION_CONFIG_ENV
    os.environ.setdefault(LOCATION_CONFIG_ENV, str(Path(repo_root) / "data" / "location.yaml"))
    # No file: every location passes and the scan says so. A malformed file is a failure
    # recorded like an unreadable scan-targets.yaml, never a guess and never a crash.
    from tools.career_scanner.company_scorer import (
        LocationConfigError, current_policy, location_filter_note)
    try:
        pol = current_policy()
        policy_error = None
    except LocationConfigError as e:
        pol, policy_error = None, f"data/location.yaml unusable: {e}"
    location_filter = policy_error or (f"policy {pol.source}" if pol else location_filter_note())
    if pol is None and not policy_error:
        print(f"  NOTE: {location_filter}", file=sys.stderr)

    try:
        targets = load_targets(repo_root)
        load_error = policy_error
        if policy_error:
            targets = []
    except (OSError, UnicodeError, yaml.YAMLError) as e:   # bad bytes too (Codex F2, r2)
        # Unreadable scan-targets.yaml: record it as a fetch failure and still write the
        # queue with the drift report, instead of dying with no queue (Grok F4, review r1).
        targets, load_error = [], f"scan-targets.yaml unreadable: {e}"
    if not targets:
        # A config that yields no targets is a FAILURE, not a quiet clean scan. Before
        # 2026-09-02 this path returned early without a queue or a fetch_failures key,
        # so /standup kept rendering the last good queue while the scanner examined
        # nothing at all -- the false-zero defect one layer above the parsers.
        errors = [{"company": "-", "ats": "-",
                   "reason": load_error or "no scannable targets in scan-targets.yaml"}]
        summary = {"total_fetched": 0, "new_roles": 0, "skipped_dupes": 0,
                   "companies_scanned": 0, "fetch_failures": len(errors),
                   "fetch_failure_detail": errors, "new_since_last_scan": 0,
                   "standing": 0, "previously_closed": 0, "cut_at_fetch": 0,
                   "skipped_repeats": 0, "skipped_repeat_roles": [], "roles": [],
                   "goals_stale": stale, "target_drift": drift,
                   "location_filter": location_filter, "fit_overlay": fit_overlay}
        if not dry_run:
            with _queue_lock(repo_root):
                _write_role_queue_locked(repo_root, [], [], errors, drift=drift,
                                         location_filter=location_filter,
                                         fit_overlay=fit_overlay, scoring_ctx=scoring_ctx)
        return summary

    all_roles = []
    errors = []
    cuts = []
    raw_counts: dict = {}
    # The scan's start orders its board counts against an overlapping scan (Codex r1 F3).
    observed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    extra = {"raw_counts": raw_counts} if _takes_raw_counts(fetch_company_roles) else {}
    for i, target in enumerate(targets):
        name = target.get("name", "?")
        ats = target.get("ats", "?")
        print(f"Scanning {name} ({ats})...", file=sys.stderr)
        roles = fetch_company_roles(target, errors=errors, cuts=cuts, **extra)
        if roles:
            all_roles.extend(roles)
            print(f"  Found {len(roles)} matching roles", file=sys.stderr)
        else:
            print(f"  No roles found", file=sys.stderr)
        # Rate limit: 0.5s between companies (T-02-09 mitigation)
        if i < len(targets) - 1:
            time.sleep(0.5)

    # Score all roles
    demo = bool(scoring_ctx.get("goals_demo"))
    for role in all_roles:
        _score_into(role, scoring_ctx)

    # Pipeline history (owner ruling, 2026-11-06), the SAME check /scan-jobs runs: every role is
    # labelled; the same role already active in the pipeline is a duplicate (counted in
    # skipped_dupes, as before); a held-back role (an exact repeat of a posting he passed
    # on, or any role at a company that declined him, R9 2026-11-18) moves to
    # skipped_repeats with its label. One definition for both scanners (the
    # dedup.filter_duplicates path read active rows through a pipe_read subprocess, a
    # second definition).
    from tools.pipeline_history import history, load_history
    past = load_history(repo_root)
    # Every role the fetch gates cut gets the same label (title-gate-1118). The check used
    # to run only on roles that passed the gate, so a cut role was never matched to a past
    # decision: a 2026-11-17 hand review labelled a cut role a fit that the pipeline
    # already recorded as withdrawn.
    for cut in cuts:
        cut["history"] = history(cut, past)["label"]
    new_roles, repeats, skipped = [], [], 0
    for role in all_roles:
        h = history(role, past)
        role["history"] = h["label"]
        if h["already_in_pipeline"]:
            skipped += 1
        elif h["held_back"]:
            repeats.append({f: role.get(f, "") for f in ("title", "company", "url", "history")})
        else:
            new_roles.append(role)
    previously_closed = tag_previously_closed(new_roles, load_closed_entries(repo_root))

    # Sort by score descending (D-05)
    # Stale goals: input order, never a faked ranking (target-drift-1106).
    if not stale:
        new_roles.sort(key=lambda r: r.get("score", 0), reverse=True)

    # Split on the ROLE-LEVEL seen-set. filter_duplicates above answered "is this in
    # the pipeline"; this answers "have I shown the user this before". Conflating the two
    # is what put the same ~30 roles into data/inbox.md every day for three weeks.
    seen = load_seen(repo_root)
    truly_new, standing = split_new_and_standing(new_roles, seen)

    summary = {
        "total_fetched": len(all_roles),
        "new_roles": len(new_roles),
        "skipped_dupes": skipped,
        "companies_scanned": len(targets),
        # A scan that examined nothing must never look like a scan that found nothing.
        "fetch_failures": len(errors),
        "fetch_failure_detail": errors,
        "new_since_last_scan": len(truly_new),
        "standing": len(standing),
        "previously_closed": previously_closed,
        # Roles the title filters or the location gate dropped at fetch, each listed
        # in the queue with its reason (scan-drops-1106).
        "cut_at_fetch": len(cuts),
        "skipped_repeats": len(repeats),
        # The held-back repeats themselves, with their labels, so /scan-companies can list
        # them (Grok F1, review r1): a count alone hides which roles they were.
        "skipped_repeat_roles": repeats,
        "goals_stale": stale,
        "goals_demo": demo,
        "target_drift": drift,
        "location_filter": location_filter,
        "fit_overlay": fit_overlay,
        "roles": new_roles,
        "empty_boards_flagged": [],
        "empty_board_error": None,
    }

    # ORDER IS LOAD-BEARING: queue first, seen-set second. A crash between them then
    # leaves a role pending-but-not-seen (it re-surfaces next scan, deduped by
    # role_key -- mild noise) rather than seen-but-never-queued (permanently invisible
    # -- data loss). Reversing these two lines re-opens the 2026-09-02 crash window.
    #
    # Both writes sit under ONE lock hold. They were separately atomic but not jointly
    # exclusive, so two scans could last-writer-wins away each other's disjoint seen
    # entries while the queue merge quietly hid it -- breaking the finality that makes
    # an acknowledgement stick.
    if not dry_run:
        with _queue_lock(repo_root):
            _write_role_queue_locked(repo_root, truly_new, standing, errors, cuts, repeats,
                                     drift=drift, location_filter=location_filter,
                                     fit_overlay=fit_overlay, scoring_ctx=scoring_ctx)
            # The seen-set was loaded above, outside this lock. Re-load it here and add
            # this scan's entries, so a research write (add_found_roles) that landed
            # between the load and now is kept, not overwritten (S2, role-research-1209).
            on_disk = load_seen(repo_root)
            for key, entry in seen.items():
                on_disk.setdefault(key, entry)
            save_seen(repo_root, on_disk)
        if extra:  # a fetch that cannot report raw counts observed nothing to record
            _flag_empty_boards(repo_root, targets, raw_counts, today, summary, observed_at)

    # NO LONGER WRITES data/inbox.md (2026-09-02). That file is 7,000+ lines, is under
    # a standing do-not-route-here instruction, and nothing has ever read the 56
    # career-scan blocks it accumulated. The queue file below is the contract instead.
    # write_inbox() is retained, unused by this path, because tests exercise it and a
    # future caller may want the human-readable rendering.

    return summary


def _flag_empty_boards(repo_root: Path, targets: list[dict], raw_counts: dict, today,
                       summary: dict, observed_at: str) -> None:
    """Hand the scan's raw posting counts to the company queue, which flags a board at 0
    (owner ruling, 2026-11-21, "4, sure"; company_queue.record_board_counts holds the rule).

    After the role queue is written, and a failure here never fails the scan: the roles
    are already safe, and the error is reported in the summary instead of swallowed."""
    def bid(t):
        return f"{t.get('ats')}:{t.get('slug')}"
    counts = [{"name": t.get("name"), "ats": t.get("ats"), "slug": t.get("slug"),
               "count": raw_counts[bid(t)], "observed_at": observed_at}
              for t in targets if bid(t) in raw_counts]
    try:
        from tools import company_queue
        # Every board this scan targets, fetched or failed: a flag on a board outside it
        # is retired, and a failed fetch keeps its board's flag (Codex r1 F2). Computed
        # before the early return, so a night with no successful count still retires
        # (Grok r1 F1).
        current = {company_queue.board_key(t.get("ats"), t.get("slug")) for t in targets
                   if t.get("ats") in RAW_COUNT_ATS and t.get("slug")}
        if not counts and not current:
            return
        out = company_queue.record_board_counts(repo_root, counts, str(today),
                                                current=current, observed_at=observed_at)
        summary["empty_boards_flagged"] = out["flagged"]
    except Exception as e:  # noqa: BLE001 -- reported, never fatal to the scan
        summary["empty_board_error"] = f"{type(e).__name__}: {e}"
        print(f"  WARNING: empty-board flags not recorded ({e})", file=sys.stderr)


def format_inbox_entry(roles: list[dict]) -> str:
    """Format scan results as inbox entry text.

    Args:
        roles: List of scored role dicts, pre-sorted by score descending.

    Returns:
        Formatted string ready to prepend to inbox.md.
    """
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "## Career Scan Results",
        "",
        f"**Scanned:** {now_str}",
        f"**New roles found:** {len(roles)}",
        "",
    ]
    for role in roles:
        score = role.get("score", 0)
        loc = role.get("location", "")
        title = role.get("title", "Unknown")
        company = role.get("company", "Unknown")
        url = role.get("url", "")
        line = f"- **[{score}/10]** {title} at {company}"
        if loc:
            line += f" ({loc})"
        if url:
            line += f" - [View]({url})"
        lines.append(line)
    lines.append("")
    lines.append(f"*Source: /scan-companies | {now_str}*")
    lines.append("")
    return "\n".join(lines)


def write_inbox(repo_root: Path, roles: list[dict]):
    """Prepend scan results to data/inbox.md, locked and atomically.

    Delegates to tools/inbox_lock.prepend_entries. This previously reimplemented
    the header scan and finished with a plain write_text() while its docstring
    claimed it followed the atomic convention — a crash mid-write truncated the
    user's inbox outright, and it ran daily on a schedule that clusters with two
    other inbox writers.
    """
    inbox_path = repo_root / "data" / "inbox.md"
    entry = format_inbox_entry(roles)
    try:
        inbox_lock.prepend_entries(inbox_path, entry)
    except (inbox_lock.LockTimeout, inbox_lock.ConcurrentModification) as exc:
        print(f"ERROR: inbox not updated ({exc}) — {len(roles)} roles NOT written",
              file=sys.stderr)
        return
    print(f"Wrote {len(roles)} roles to {inbox_path}", file=sys.stderr)


# ---------------------------------------------------------------------------
# The queue file: the machine-readable contract between this producer and /standup.
# ---------------------------------------------------------------------------

ROLE_QUEUE_FILENAME = ".role-queue.json"


def role_queue_path(repo_root: Path) -> Path:
    """THE path. /standup reads this exact function's output.

    Producer and consumer pointing at different paths, silently, is the defect that
    hid ~30 scored roles a day for three weeks: the scanner wrote data/inbox.md while
    the standup skill globbed the inbox/ DIRECTORY for career-scan files that had never
    existed. tests/scripts/test_role_queue_path_contract.py pins the pair.
    """
    return Path(repo_root) / "tools" / ROLE_QUEUE_FILENAME


# A pending log this long means the reader has stopped acknowledging. Nothing is
# dropped at the cap -- dropping is the defect this whole mechanism exists to prevent
# -- but the overflow is reported so a dead consumer is visible instead of silent.
PENDING_WARN_AT = 200


@contextlib.contextmanager
def _queue_lock(repo_root: Path, timeout: float = 30.0):
    """Advisory lock over the queue file AND the seen-set beside it.

    Uses tools/inbox_lock, the one existing precedent in this repo, rather than a
    second competing scheme. Honest scope, per that module: a writer that does not
    take this lock (a hand edit, an editor save) is not excluded.

    FAILS OPEN when the lock cannot be MADE, deliberately. The sidecar lives in
    ~/.cache/jobsearch-locks, outside the repo, so it can be unwritable in a restricted
    environment (a sandbox, a container, a read-only home). Locking is an optimisation
    against a race that needs two simultaneous scans; losing the whole nightly run
    because a cache directory was unwritable would be a far larger failure than the race
    it prevents. A guard must never break the thing it guards.

    FAILS CLOSED when the lock is HELD (LockTimeout). That is the second scan this lock
    exists for, and writing anyway lets one scan's roles be replaced by the other's
    (647.F4, 649.F3). The scan raises before save_seen, so nothing is marked seen and
    its roles come back on the next scan.

    Set JOBSEARCH_LOCK_DIR to relocate the sidecar.
    """
    # The try wraps ACQUISITION ONLY. An earlier version wrapped the `yield` too, which
    # made the contextmanager swallow every OSError raised by the body -- including a
    # failed queue write, the exact failure whose propagation keeps save_seen from
    # running. A fail-open guard must fail open on its own failure, never on yours.
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(
                inbox_lock.file_lock(role_queue_path(repo_root), timeout=timeout))
        except inbox_lock.LockTimeout:
            raise                    # a subclass of OSError: held, not unmakeable
        except OSError as exc:
            print(f"  WARNING: proceeding without the queue lock ({exc}); "
                  f"a concurrent scan could race", file=sys.stderr)
        yield


def write_queue_payload(repo_root: Path, payload: dict) -> Path:
    """Atomically replace the queue file. The single write path for the queue."""
    import os
    import tempfile

    path = role_queue_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The temp file carries the queue's name so an interrupted write leaves a file that
    # .gitignore's tools/.*-queue* covers: it holds the full queue (Fable s4f F3).
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, default=str)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def read_queue_payload(repo_root: Path) -> dict:
    """The queue as a dict, or {} when absent/unreadable/wrong-shaped.

    Never raises: this is called on the write path of a nightly job, and a corrupt
    queue must degrade to "start a fresh one", never abort the scan.
    """
    path = role_queue_path(repo_root)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _quarantine(path, f"{type(exc).__name__}: {exc}")
        return {}
    if not isinstance(payload, dict):
        _quarantine(path, f"top level is {type(payload).__name__}, expected an object")
        return {}
    return payload


def _quarantine(path: Path, reason: str) -> None:
    """Move a corrupt queue aside instead of overwriting it.

    The pending log is the only record that roles were found and not yet seen. A
    corrupt file therefore holds evidence, and the next scan would otherwise silently
    replace it with a fresh empty one -- destroying the only trace of what was lost.
    """
    import os
    print(f"  CORRUPT role queue at {path} ({reason}); "
          f"quarantining to {path.name}.corrupt", file=sys.stderr)
    try:
        os.replace(path, path.with_suffix(path.suffix + ".corrupt"))
    except OSError:
        pass


def read_pending(repo_root: Path) -> list[dict]:
    """Roles written but NOT YET acknowledged by a reader.

    THE PENDING LOG. Before 2026-09-02 the queue's `new` list was replaced wholesale on
    every scan while the seen-set was stamped unconditionally, so a role written by
    scan A and not read before scan B was marked seen, dropped from `new`, and became
    permanently invisible. That happened live: 22 roles including three 7/10 in-lane
    Deployment Strategist reqs, recovered only by clearing the seen-set by hand.

    The seen-set tracks "written once". This tracks "surfaced to a human", and only an
    explicit acknowledge() from the reader clears it. Fail-safe direction is deliberate
    and must never be inverted: an unacknowledged role RE-SURFACES (mild noise), it does
    not disappear (data loss).
    """
    new = read_queue_payload(repo_root).get("new", [])
    return [r for r in new if isinstance(r, dict)] if isinstance(new, list) else []


def write_role_queue(repo_root: Path, new_roles: list[dict],
                     standing: list[dict], errors: list[dict]) -> Path:
    """Merge this scan's new roles into the pending log and write the queue atomically.

    MERGE, never replace. See read_pending for why: replacement is the silent-loss
    defect. `standing` and the failure detail describe THIS scan and are replaced;
    `new` accumulates until acknowledged.

    Deliberately NOT data/inbox.md: that file is 7,000+ lines, is under a standing
    do-not-route-here instruction, and nothing reads it.
    """
    from datetime import datetime, timezone
    from tools.career_scanner.dedup import role_key

    # Read-modify-write under the lock. Atomic replace prevents a TORN file, not a
    # LOST UPDATE: two scans could both read the same pending log, each append its own
    # roles, and the second replace would drop the first's. `errors` and `standing`
    # are last-writer-wins by design (they describe one scan); `new` must never be.
    with _queue_lock(repo_root):
        return _write_role_queue_locked(repo_root, new_roles, standing, errors)


# The keys every row add_found_roles writes carries (S2, role-research-1209; read by S3's
# daily table). A key the caller did not supply gets the empty value of its type.
FOUND_ROLE_DEFAULTS = {"board_slug": "", "family_match": "", "location": "",
                       "secondary_locations": [], "posted_pay": "", "published_at": ""}
FOUND_ROLE_REQUIRED = ("title", "company", "url", "source")


def add_found_roles(repo_root: Path, roles: list[dict], scoring_ctx: dict | None = None,
                    today: str | None = None) -> dict:
    """Put roles found outside the nightly scan (a research run, a newsletter) in the queue.

    THE entry point for every non-scan source (one-queue-1209). Under _queue_lock:
      - a role missing title, company, url or source is refused (counted, never written);
      - a role whose dedup.role_key is already in the scan's seen-set is skipped, so a role
        the owner saw or skipped is never proposed again by either source (settled #4);
      - a role already pending is skipped;
      - the rest are appended to `new` and to the seen-set, queue first, seen second (the
        crash-order rule of scan_all_targets).
    In the queue it changes only `new`, `new_count` and `pending_overflow`: the scan's own
    fields (scanned_at, fetch_failures, fetch_failure_detail) feed cli.py's once-a-day guard
    and must never be restamped by a research write. The score is set the one way,
    _score_into (score_role on fresh goals, None on stale)."""
    from datetime import date
    from tools.career_scanner.dedup import load_seen, role_key, save_seen
    from tools.career_scanner.scorer import load_scoring_context

    today = today or date.today().isoformat()
    if scoring_ctx is None:
        scoring_ctx = load_scoring_context(repo_root)
    counts = {"roles_in": len(roles), "added": 0, "skipped_pending": 0, "skipped_seen": 0,
              "refused": 0, "refused_detail": []}
    with _queue_lock(repo_root):
        payload = read_queue_payload(repo_root)
        pending = read_pending(repo_root)
        seen = load_seen(repo_root)
        have = {role_key(r) for r in pending}
        added = []
        for role in roles:
            missing = [k for k in FOUND_ROLE_REQUIRED
                       if not isinstance(role.get(k), str) or not role.get(k).strip()]
            if missing:
                counts["refused"] += 1
                counts["refused_detail"].append(
                    {"url": role.get("url", ""), "missing": missing})
                continue
            key = role_key(role)
            if key in seen:
                counts["skipped_seen"] += 1
                continue
            if key in have:
                counts["skipped_pending"] += 1
                continue
            row = {**FOUND_ROLE_DEFAULTS, **role}
            row["secondary_locations"] = list(row.get("secondary_locations") or [])
            row["first_seen"] = today
            _score_into(row, scoring_ctx)
            have.add(key)
            added.append(row)
        counts["added"] = len(added)
        if added:
            pending.extend(added)
            payload["new"] = pending
            payload["new_count"] = len(pending)
            payload["pending_overflow"] = len(pending) > PENDING_WARN_AT
            write_queue_payload(repo_root, payload)
            for row in added:
                seen[role_key(row)] = {"first_seen": today, "company": row["company"],
                                       "title": row["title"], "source": row["source"]}
            save_seen(repo_root, seen)
    return counts


def _write_role_queue_locked(repo_root: Path, new_roles: list[dict],
                             standing: list[dict], errors: list[dict],
                             cuts: list[dict] | None = None,
                             repeats: list[dict] | None = None,
                             drift: dict | None = None,
                             location_filter: str | None = None,
                             fit_overlay: str | None = None,
                             scoring_ctx: dict | None = None) -> Path:
    """The merge itself. Caller MUST already hold _queue_lock.

    `scoring_ctx` is the scan's scoring context. On fresh goals every carried-over
    pending row with no score is scored with it (funnel-scan-1208): a stale-goals scan
    leaves its roles unscored, and role_queue_read sorts unscored rows first, so they
    sat ahead of every scored role at /standup until rescored by hand. A row that has a
    score keeps it; a stale context, or none, scores nothing."""
    from tools.career_scanner.dedup import role_key

    # A pending role this scan holds back (R9: its company declined the user; or an exact repeat
    # of a posting he passed on) leaves the pending log: it is on THIS payload's
    # skipped_repeats with its label, so it moves to a visible list, never silently
    # (Codex r2 F1).
    held = {role_key(r) for r in (repeats or [])}
    pending = [r for r in read_pending(repo_root) if role_key(r) not in held]
    # A pending role keeps its first-seen object, but a closed-row tag found by a LATER
    # scan must still reach it: the role is then standing, not new, and /standup reads
    # only the pending log (615.F1).
    tagged_now = {role_key(r): r["previously_closed"]
                  for r in [*new_roles, *standing] if r.get("previously_closed")}
    labelled_now = {role_key(r): r["history"] for r in [*new_roles, *standing] if "history" in r}
    for role in pending:
        tag = tagged_now.get(role_key(role))
        if tag:
            role["previously_closed"] = tag
        if role_key(role) in labelled_now:   # the label reflects the pipeline as of THIS scan
            role["history"] = labelled_now[role_key(role)]
    if scoring_ctx is not None and not scoring_ctx["goals_stale"]:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for role in pending:
            if role.get("score") is None:
                # A stored row score_role cannot score (a null title, department or team)
                # keeps score None and says why, on the row and on stderr. It must never
                # stop this write: a queue that stops writing blinds /standup, which is
                # worse than one unscored row (Fable F1, org ruling 2026-12-09).
                try:
                    _score_into(role, scoring_ctx)
                except Exception as e:   # noqa: BLE001 -- any scorer failure, same answer
                    role["score"] = None
                    role["rescore_error"] = f"{type(e).__name__}: {e}"
                    print(f"  WARNING: could not rescore {role.get('url', '?')}: "
                          f"{role['rescore_error']}", file=sys.stderr)
                    continue
                role.pop("rescore_error", None)
                role["rescored_at"] = stamp
    have = {role_key(r) for r in pending}
    for role in new_roles:
        key = role_key(role)
        if key in have:
            continue
        have.add(key)
        pending.append(role)
    return write_queue_payload(repo_root, _queue_payload(
        pending, new_roles, standing, errors, cuts, repeats, drift, location_filter,
        fit_overlay))


def cut_list_problem(payload: dict) -> str | None:
    """Why the queue's cut_at_fetch list cannot be trusted, or None when it can.

    THE one check for every reader of cut_at_fetch (title_cut_ruling.load_cuts,
    role_queue_read.read_queue). A corrupt list must read as unavailable, never as a
    shorter list or a smaller count: silently skipping bad entries is the defect this
    replaces (parked P1, funnel-page-1118 tip review; fixed 2026-11-21). Call only when
    the key is present; an absent list is each reader's own policy (old queues).
    cut_at_fetch_count is checked only when present, for queues written before it."""
    raw = payload.get("cut_at_fetch")
    if not isinstance(raw, list):
        return f"cut_at_fetch is not a list ({type(raw).__name__})"
    bad = sum(1 for c in raw if not isinstance(c, dict))
    if bad:
        return f"{bad} of {len(raw)} cut_at_fetch entries are not an object"
    if "cut_at_fetch_count" in payload:
        n = payload["cut_at_fetch_count"]
        if not isinstance(n, int) or isinstance(n, bool):
            return f"cut_at_fetch_count is not an integer ({n!r})"
        if n != len(raw):
            return f"cut_at_fetch_count is {n} but the list lists {len(raw)}"
    return None

def _queue_payload(pending: list[dict], new_roles: list[dict],
                   standing: list[dict], errors: list[dict],
                   cuts: list[dict] | None = None,
                   repeats: list[dict] | None = None,
                   drift: dict | None = None,
                   location_filter: str | None = None,
                   fit_overlay: str | None = None) -> dict:
    from datetime import datetime, timezone

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # The count of what the reader OWES a look at, not of what this scan found.
        "new_count": len(pending),
        "new_this_scan": len(new_roles),
        "standing_count": len(standing),
        # A scan that examined nothing must never look like one that found nothing.
        "fetch_failures": len(errors),
        "fetch_failure_detail": errors,
        "pending_overflow": len(pending) > PENDING_WARN_AT,
        "new": pending,
        "standing": standing[:25],
        # THIS scan's fetch-time cuts, replaced each scan like `standing`: the list
        # exists so a cut is never silent, not as a backlog to work through.
        "cut_at_fetch_count": len(cuts or []),
        "cut_at_fetch": list(cuts or []),
        # THIS scan's held-back roles (an exact repeat of a posting the user passed on, or a
        # role at a company that declined him), with their history label
        # (pipeline_history.history's held_back), never silently.
        "skipped_repeats": list(repeats or []),
        # THIS scan's target-drift report (tools/target_drift.py) and goals.md staleness.
        # On stale goals no role in this scan was ranked (target-drift-1106).
        "target_drift": drift,
        "goals_stale": (drift or {}).get("goals_stale"),
        # The location policy this scan used, or the no-filter note (owner ruling G2): the
        # queue is what /standup reads, so stderr alone is not enough (review 1745.F1).
        "location_filter": location_filter,
        # Whether the revealed-fit overlay ranked this scan: loaded | absent |
        # unusable: <why> (115.F3); None when the scan could not tell.
        "fit_overlay": fit_overlay,
    }
