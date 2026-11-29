"""company_scorer.py - deterministic company-fit scorer for /discover-companies.

Scores a discovered company 1-10 against goals.md. Geography is a hard GATE
applied before the weighted dimensions, from the user's location policy in
data/location.yaml (home area passes; flagged nearby towns are penalised; outside
the region is excluded; no policy file means no location filter).

Weighted dimensions (geo-valid companies only), defaults configurable via
discover-presets.yaml scoring_weights:
  stage   (0.50) - funding stage vs target band (Series B/C/D preferred)
  sector  (0.30) - industry/description vs target_industries from goals.md
  keyword (0.20) - lane keywords present in description (tiebreaker)
"""
import json
import os
import re
import sys
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

DEFAULT_WEIGHTS = {"stage": 0.50, "sector": 0.30, "keyword": 0.20}

# Cost of an UNVERIFIED location, as a fraction of the raw score. Sits between the
# region band (0.2) and the nearby band (0.6). Named rather than inlined so the geo bands
# read as one ladder: home 0.0 < region 0.2 < UNKNOWN 0.5 < nearby 0.6 < out 1.0.
_UNKNOWN_LOCATION_PENALTY = 0.5

# ---------------------------------------------------------------- the location policy
#
# The home area, the flagged commute towns and the wider region are the USER's policy, read
# from the gitignored data/location.yaml (template: examples/data/location.yaml; owner
# ruling G1, 2026-11-28). No owner value is a code default: with no config, every location
# passes and the scan says "no location filter set" (G2). Band codes name the user's policy,
# not one city: "home", "nearby" (a flagged commute town), "region" (the wider area). They
# were "sf", "peninsula" and "bay" until S1 2026-11-29; band_code() reads a value written
# under the old codes (a company-queue row, an inbox drip) as the new one.
#
# Classification order is mechanism, the same for every user: home first (a multi-office
# string naming home anywhere is home), then nearby, then region, then remote, else
# excluded. A home term is a whole word not preceded by one of `not_after` ("South San
# Francisco" is a nearby town, not home); nearby and region terms are substrings.

LOCATION_CONFIG_ENV = "JOBSEARCH_LOCATION_CONFIG"
_REPO = Path(__file__).resolve().parents[2]
NO_FILTER_NOTE = "no location filter set: every location passes (add data/location.yaml; template examples/data/location.yaml)"
_REMOTE = re.compile(r"\b(?:remote|anywhere|work from home|wfh)\b")

# Every band location_band can return, in classification order.
BANDS = ("home", "nearby", "region", "remote", "excluded", "unknown")
# Written values from before the rename, read as the new code. The one map; tested by
# tests/scripts/test_location_band.py.
LEGACY_BANDS = {"sf": "home", "peninsula": "nearby", "bay": "region"}
REMOTE_VALUES = ("drop", "pass")


def band_code(value) -> str | None:
    """A band as written anywhere (old or new code) as the current code; None when it is
    not a band at all."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return LEGACY_BANDS.get(v) or (v if v in BANDS else None)


class LocationConfigError(ValueError):
    """data/location.yaml exists but cannot be used. The scan stops rather than guess."""


@dataclass(frozen=True)
class LocationPolicy:
    home: tuple
    not_after: tuple
    aliases: tuple          # ((pattern, replacement), ...)
    nearby: tuple
    region: tuple
    remote: str             # "drop" (default) or "pass": whether remote-only seats are kept
    source: str


def policy_path() -> Path:
    """The policy file: $JOBSEARCH_LOCATION_CONFIG, else <repo>/data/location.yaml."""
    env = os.environ.get(LOCATION_CONFIG_ENV)
    return Path(env) if env else _REPO / "data" / "location.yaml"


def _norm(text: str) -> str:
    """Punctuation other than "." reads as a space; lowercased; spaces collapsed. The same
    for a job's location and the policy's terms, so 'washington, dc' meets 'Washington,
    DC' (review 1747.F1)."""
    return " ".join(re.sub(r"[^\w.]+", " ", text or "").split()).lower()


def _terms(v, key) -> tuple:
    if v is None:
        return ()
    if not isinstance(v, list) or not all(isinstance(t, str) and t.strip() for t in v):
        raise LocationConfigError(f"{key}: a list of non-empty strings")
    return tuple(_norm(t) for t in v)


def load_policy(path: Path | None = None) -> LocationPolicy | None:
    """The policy at `path` (default policy_path()); None when the file does not exist.
    Raises LocationConfigError on a file that exists but is malformed or has no home."""
    import yaml
    path = Path(path) if path else policy_path()
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as e:
        raise LocationConfigError(f"{path}: {e}") from e
    if not isinstance(data, dict):
        raise LocationConfigError(f"{path}: expected a mapping")
    unknown = set(data) - {"home", "nearby", "region", "remote"}
    if unknown:
        raise LocationConfigError(f"{path}: unknown key(s) {sorted(unknown)}")
    home = data.get("home") or {}
    extra = set(home) - {"terms", "aliases", "not_after"} if isinstance(home, dict) else set()
    if extra:   # a typo'd key under home is an error, as at the top level (review 1747.F2)
        raise LocationConfigError(f"{path}: unknown key(s) under home: {sorted(extra)}")
    if not isinstance(home, dict) or not _terms(home.get("terms"), "home.terms"):
        raise LocationConfigError(f"{path}: home.terms is required (the places that count as home)")
    aliases = home.get("aliases") or {}
    if not isinstance(aliases, dict):
        raise LocationConfigError(f"{path}: home.aliases: a mapping of spelling -> term")
    remote = data.get("remote", "drop")
    if remote not in REMOTE_VALUES:
        raise LocationConfigError(f"{path}: remote: drop or pass, not {remote!r}")
    return LocationPolicy(
        home=_terms(home.get("terms"), "home.terms"),
        not_after=_terms(home.get("not_after"), "home.not_after"),
        aliases=tuple((str(k).lower(), _norm(str(v))) for k, v in aliases.items()),
        nearby=_terms(data.get("nearby"), "nearby"), region=_terms(data.get("region"), "region"),
        remote=remote, source=str(path))


_CACHE: dict = {}


def current_policy() -> LocationPolicy | None:
    """load_policy() for the configured path, re-read when the file's mtime changes."""
    path = policy_path()
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = load_policy(path)
    return _CACHE[key]


def _home_re(pol: LocationPolicy) -> re.Pattern:
    alts = "|".join(re.escape(t) for t in sorted(pol.home, key=len, reverse=True))
    behind = "".join(f"(?<!{re.escape(w)} )" for w in pol.not_after)
    # (?<!\w)/(?!\w), not \b: a term ending in "." ("washington d.c.") never meets a \b
    # before a space or the end of the text (review r2 1353 G3 F4, G1 F4).
    return re.compile(behind + r"(?<!\w)(?:" + alts + r")(?!\w)")


def _term_in(term: str, loc: str) -> bool:
    """A whole policy term in the location: 'ny' is not in 'sunnyvale' (review r2 1353 G3 F2)."""
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", loc) is not None


def _alias_re(spelling: str) -> re.Pattern:
    # "s.f." as written, not inside a longer dotted token (r1, r2 of scan-drops-1106), and
    # not the start of a longer word: alias 'ny' must not turn 'nyc' into 'new yorkc'
    # (review r2 1353 G3 F3).
    return re.compile(r"(?<![a-z.])" + re.escape(spelling) + r"(?![a-z0-9])")


def location_band(location, policy: LocationPolicy | None | str = "current") -> str:
    """The ONE location classifier: home | nearby | region | remote | excluded | unknown.

    A multi-office string ("NYC / SF", "San Francisco, Palo Alto") is home when a home
    term appears ANYWHERE in it, checked before the nearby towns: a nearby office listed
    beside home used to drop the role (Grok 941.F2). Remote only when no office in the
    policy is named. geo_gate (companies) and scanner.geo_ok (roles) map this band to
    their own policy; neither classifies on its own. With no policy file, every location
    is "unknown", which both gates pass (G2).
    """
    pol = current_policy() if policy == "current" else policy
    # Punctuation other than "." reads as a space, so "South-San Francisco" and "South, San
    # Francisco" are the nearby town (Codex F2 / Grok F4 r1; Codex F2 r2). Offices split by
    # commas or slashes still each match ("Austin, San Francisco" is home).
    loc = _norm(location)
    if pol is None or not loc:
        return "unknown"
    for spelling, term in pol.aliases:
        loc = _alias_re(spelling).sub(term, loc)
    if _home_re(pol).search(loc):
        return "home"
    if any(_term_in(t, loc) for t in pol.nearby):
        return "nearby"
    if any(_term_in(t, loc) for t in pol.region):
        return "region"
    if _REMOTE.search(loc):
        return "remote"
    return "excluded"


def location_filter_note() -> str:
    """'' when a policy is set; the no-filter sentence otherwise, for the scan to print."""
    return "" if current_policy() is not None else NO_FILTER_NOTE


def remote_passes(policy: LocationPolicy | None | str = "current") -> bool:
    """True when the policy says `remote: pass` (remote-only seats are kept)."""
    pol = current_policy() if policy == "current" else policy
    return pol is not None and pol.remote == "pass"


def is_nearby(location: str) -> bool:
    """True if the location is a flagged nearby town (band "nearby") and not home.

    Exposed separately from geo_gate because the two consumers want different
    behaviour for the same fact. The company-discovery path wants a nearby town
    *flagged* (penalty 0.6, still scored); the nightly role scan wants it
    *dropped* (scanner.geo_ok).
    """
    return location_band(location) == "nearby"


is_peninsula = is_nearby   # the name callers used before the band rename


def geo_gate(location: str) -> dict:
    """Hard geography gate for a COMPANY, mapped from location_band.

    Returns dict: pass (bool), penalty (0-1 multiplier subtracted),
    flag (bool, surface for review), excluded (bool, floor score to 1), band.

    Unknown location: don't exclude, but do NOT score it as home. Until 2026-09-14
    this returned penalty 0.0, byte-identical to the home branch, so a company
    with no location data sorted as if it were verified local. That is how a New York
    company reached score 5 and led a 45-company triage. It is not excluded, because
    enrichment genuinely misses the location of real home-area companies and excluding
    would trade a fail-open for a silent fail-closed. The penalty sits between the region
    (0.2) and nearby (0.6) bands: most unknowns in practice were not home (12 of 44
    screened failed geography outright, 2026-09-14).

    Remote-only is excluded for a company and, in scanner.geo_ok, for a role, unless the
    policy says `remote: pass` (then kept, flagged; the default `drop` follows the owner
    ruling of 2026-11-06).
    """
    band = location_band(location)
    if band == "remote" and remote_passes():
        return {"band": band, **_REMOTE_PASS_GATE}
    return {"band": band, **_COMPANY_GATE[band]}


_COMPANY_GATE = {
    "unknown": {"pass": True, "penalty": _UNKNOWN_LOCATION_PENALTY, "flag": True, "excluded": False},
    "home": {"pass": True, "penalty": 0.0, "flag": False, "excluded": False},
    "nearby": {"pass": True, "penalty": 0.6, "flag": True, "excluded": False},
    "region": {"pass": True, "penalty": 0.2, "flag": True, "excluded": False},
    "remote": {"pass": False, "penalty": 1.0, "flag": True, "excluded": True},
    "excluded": {"pass": False, "penalty": 1.0, "flag": True, "excluded": True},
}
# `remote: pass`: a remote company is kept, flagged, with the region's penalty.
_REMOTE_PASS_GATE = {"pass": True, "penalty": 0.2, "flag": True, "excluded": False}


# Funding stage ladder. Target band is Series B/C/D; center = Series C (4).
# Note: no bare "public" key - it false-matches "public sector" in the
# description fallback path; use "public company"/"publicly traded"/ipo/exchange.
STAGE_LEVELS = {
    "pre-seed": 0, "preseed": 0,
    "seed": 1,
    "series a": 2,
    "series b": 3,
    "series c": 4,
    "series d": 5,
    "series e": 6,
    "public company": 8, "publicly traded": 8, "ipo": 8, "acquired": 8,
    "nasdaq": 8, "nyse": 8,
}
_TARGET_STAGE = 4  # Series C


def _word_match(token: str, text: str) -> bool:
    """Whole-word (boundary-anchored) membership test, so 'ai' does not match
    'maintenance' and 'seed' does not match 'seeded'."""
    return re.search(r"\b" + re.escape(token) + r"\b", text) is not None


def parse_stage(text: str):
    """Return an integer stage level from free text, or None if not found.

    Longest keys first so 'series c' wins over a stray 'c'. Word-boundary
    matched so 'seed' does not fire on 'seeded'.
    """
    t = (text or "").lower()
    for key in sorted(STAGE_LEVELS, key=len, reverse=True):
        if _word_match(key, t):
            return STAGE_LEVELS[key]
    return None


def _score_stage(stage_level) -> float:
    """Distance-penalized score around the target band. Unknown -> neutral 5."""
    if stage_level is None:
        return 5.0
    raw = 10.0 - abs(stage_level - _TARGET_STAGE) * 2.5
    return max(1.0, min(10.0, raw))


def _clean_industry_term(term: str) -> str:
    """Strip parenthetical qualifiers and surrounding punctuation."""
    return re.sub(r"\s*\(.*?\)\s*", " ", term).strip().lower()


def _score_sector(text: str, target_industries: list) -> float:
    """Dimension: sector/lane fit. Substring hit on any target industry -> 8,
    else a weak fuzzy fallback, else neutral when no targets configured."""
    if not target_industries:
        return 5.0
    t = (text or "").lower()
    if not t:
        return 3.0
    for ind in target_industries:
        term = _clean_industry_term(ind)
        if term and term in t:
            return 8.0
    best = 0.0
    for ind in target_industries:
        term = _clean_industry_term(ind)
        if term:
            best = max(best, SequenceMatcher(None, t[:300], term).ratio())
    return max(3.0, best * 10.0)


def _score_keyword(text: str, keywords: list) -> float:
    """Dimension: lane keyword overlap. Count distinct keyword hits, * 2, cap 10."""
    if not keywords:
        return 3.0
    t = (text or "").lower()
    matched = sum(1 for k in keywords if _word_match(k.lower(), t))
    return min(10.0, float(matched * 2))


def _company_fit_overlay(text: str, fit_spec: dict) -> float:
    """Company-level slice of the revealed-fit overlay: down-rank off-lane DOMAINS.

    Only the DOMAIN not-fits apply at the company level (e.g. a CPQ / deal-pricing
    company). The title-shape screen and role-shape not-fits are role-level and live
    in scorer.py. Patterns come from the owner's hand-labeled fit-spec.yaml. Returns
    0.0 with no fit_spec, so scoring is unchanged without it.
    """
    if not fit_spec:
        return 0.0
    t = (text or "").lower()
    patterns = fit_spec.get("not_fit_domain_patterns") or []
    if any(str(p).lower() in t for p in patterns):
        return (fit_spec.get("weights") or {}).get("not_fit_domain", -3.0)
    return 0.0


def score_company(candidate: dict, context: dict,
                  weights: dict = None, keywords: list = None) -> dict:
    """Score a discovered company 1-10.

    candidate keys used: location, description, industry, about, stage_text.
    context: output of scorer.load_scoring_context (uses target_industries).
    Returns: {score, breakdown, geo_flag, excluded}.
    """
    weights = weights or DEFAULT_WEIGHTS
    keywords = keywords or []

    gate = geo_gate(candidate.get("location") or "")
    if gate["excluded"]:
        return {"score": 1, "breakdown": {"geo": "excluded"},
                "geo_flag": True, "geo_band": gate["band"], "excluded": True}

    desc = " ".join(filter(None, [
        candidate.get("description", ""),
        candidate.get("industry", ""),
        candidate.get("about", ""),
    ]))
    # Stage comes only from the explicit stage field. Parsing the description let a
    # customer's or competitor's stage stand in for the company's (finding 38.F2);
    # unknown scores neutral.
    stage_text = candidate.get("stage_text") or ""

    d_stage = _score_stage(parse_stage(stage_text))
    d_sector = _score_sector(desc, context.get("target_industries", []))
    d_keyword = _score_keyword(desc, keywords)

    raw = (weights["stage"] * d_stage
           + weights["sector"] * d_sector
           + weights["keyword"] * d_keyword)
    raw *= (1.0 - gate["penalty"])
    fit_overlay = _company_fit_overlay(desc, context.get("fit_spec") or {})
    raw += fit_overlay
    score = max(1, min(10, round(raw)))

    return {
        "score": score,
        "breakdown": {
            "stage": round(d_stage, 1),
            "sector": round(d_sector, 1),
            "keyword": round(d_keyword, 1),
            "geo_penalty": gate["penalty"],
            "fit_overlay": fit_overlay,
        },
        "geo_flag": gate["flag"],
        "geo_band": gate["band"],
        "excluded": False,
    }


# ---------------------------------------------------------------- writing data/location.yaml
#
# /setup-goals turns the user's geography answer into data/location.yaml with this command
# (O5, S1 2026-11-29). The file is built, read back through load_policy (the scan's own
# loader) from a temp file, and only then moved into place: a policy the loader refuses is
# never written. It prints the band each --check location gets, so the user sees the
# verdicts before the first scan.

def render_policy(home, aliases, not_after, nearby, region, remote) -> str:
    """The YAML text for a policy (json-quoted strings are valid YAML)."""
    q = lambda xs: "[" + ", ".join(json.dumps(x) for x in xs) + "]"
    lines = ["# Written by /setup-goals (company_scorer.py write-location); edit freely.",
             "# Template and the rules for each key: examples/data/location.yaml.",
             "home:", f"  terms: {q(home)}"]
    if aliases:
        lines.append("  aliases: {" + ", ".join(f"{json.dumps(k)}: {json.dumps(v)}"
                                                for k, v in aliases) + "}")
    if not_after:
        lines.append(f"  not_after: {q(not_after)}")
    lines += [f"nearby: {q(nearby)}", f"region: {q(region)}", f"remote: {remote}"]
    return "\n".join(lines) + "\n"


def write_location(repo_root: Path, home, aliases, not_after, nearby, region, remote,
                   checks, replace: bool = False) -> tuple[int, dict]:
    target = Path(repo_root) / "data" / "location.yaml"
    if target.exists() and not replace:
        return 1, {"refused": "data/location.yaml exists; pass --replace after the user agrees"}
    tmp = target.with_suffix(".yaml.tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(render_policy(home, aliases, not_after, nearby, region, remote),
                   encoding="utf-8")
    try:
        pol = load_policy(tmp)
    except LocationConfigError as e:
        tmp.unlink()
        return 2, {"error": str(e).replace(str(tmp), "data/location.yaml")}
    os.replace(tmp, target)
    return 0, {"written": str(target),
               "checks": {c: location_band(c, pol) for c in checks}}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Write data/location.yaml from a geography answer.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write-location")
    w.add_argument("--repo-root", default=str(_REPO))
    w.add_argument("--home", action="append", default=[], help="a place that counts as home")
    w.add_argument("--alias", action="append", default=[], help="spelling=home term")
    w.add_argument("--not-after", action="append", default=[])
    w.add_argument("--nearby", action="append", default=[])
    w.add_argument("--region", action="append", default=[])
    w.add_argument("--remote", choices=REMOTE_VALUES, default="drop")
    w.add_argument("--check", action="append", default=[], help="a location to show the band of")
    w.add_argument("--replace", action="store_true")
    a = ap.parse_args(argv)
    bad = [x for x in a.alias if "=" not in x or not all(p.strip() for p in x.split("=", 1))]
    if bad:   # a mistyped alias must not vanish (Fable r1 2045.F9)
        print(json.dumps({"error": f"--alias takes spelling=home term; not {bad}"}, indent=2))
        return 2
    aliases = [tuple(p.strip() for p in x.split("=", 1)) for x in a.alias]
    code, out = write_location(Path(a.repo_root), a.home, aliases, a.not_after, a.nearby,
                               a.region, a.remote, a.check, a.replace)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
