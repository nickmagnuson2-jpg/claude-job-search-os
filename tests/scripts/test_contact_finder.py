"""Tests for tools/contact_finder.py - the Exa-based contact finder that retired
the Selenium LinkedIn scraper.

Covers the pure deterministic layer: profile-URL filtering, URL canonicalization
+ dedup, name-from-title extraction (the fabrication-guard surface), reach
parsing, company-mention routing, runtime token loading, and result normalization
+ bucketing. Exa I/O is exercised by the live run, not here.

PII gate: this file is public - all names/companies are placeholders.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MOD_PATH = REPO_ROOT / "tools" / "contact_finder.py"

spec = importlib.util.spec_from_file_location("contact_finder", MOD_PATH)
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


# --------------------------------------------------------------------------- #
# is_profile_url
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("url,expected", [
    ("https://www.linkedin.com/in/jane-doe-12345", True),
    ("https://linkedin.com/in/jsmith", True),
    ("https://de.linkedin.com/in/hans-müller", True),
    ("https://www.linkedin.com/posts/jane-doe_activity-123", False),
    ("https://www.linkedin.com/company/acme-ai", False),
    ("https://www.linkedin.com/school/some-university", False),
    ("", False),
    (None, False),
])
def test_is_profile_url(url, expected):
    assert cf.is_profile_url(url) is expected


# --------------------------------------------------------------------------- #
# canonicalize_url + slug_from_url + dedup semantics
# --------------------------------------------------------------------------- #
def test_canonicalize_strips_params_and_country_subdomain():
    a = cf.canonicalize_url("https://www.linkedin.com/in/jane-doe-9b67?trk=abc&x=1")
    b = cf.canonicalize_url("https://de.linkedin.com/in/jane-doe-9b67/")
    c = cf.canonicalize_url("http://LINKEDIN.com/in/jane-doe-9b67#exp")
    assert a == b == c == "linkedin.com/in/jane-doe-9b67"


def test_slug_trims_trailing_id():
    assert cf.slug_from_url("https://www.linkedin.com/in/jane-doe-26920336") == "jane doe"
    assert cf.slug_from_url("https://www.linkedin.com/in/jsmith") == "jsmith"


# --------------------------------------------------------------------------- #
# extract_name - the fabrication-guard surface
# --------------------------------------------------------------------------- #
def test_extract_name_plain():
    assert cf.extract_name("Jane Doe", "https://www.linkedin.com/in/jane-doe-123") == "Jane Doe"


def test_extract_name_with_headline_and_linkedin_suffix():
    got = cf.extract_name("Jane Doe - Head of Ops at Acme | LinkedIn",
                          "https://www.linkedin.com/in/jane-doe-123")
    assert got == "Jane Doe"


def test_extract_name_all_caps_titlecased():
    assert cf.extract_name("JANE DOE", "https://www.linkedin.com/in/jane-doe-9") == "Jane Doe"


def test_extract_name_post_prefix_stripped():
    got = cf.extract_name("Post by John Roe", "https://www.linkedin.com/in/john-roe-5")
    assert got == "John Roe"


def test_extract_name_rejects_linkedin_member():
    assert cf.extract_name("LinkedIn Member", "https://www.linkedin.com/in/abc") is None


def test_extract_name_rejects_slug_mismatch():
    # Title name shares no token with the URL slug -> untrustworthy -> drop.
    assert cf.extract_name("Marketing Team", "https://www.linkedin.com/in/jane-doe-123") is None


# G102: many people pick a LinkedIn address that joins their names (janesmith, jsmith).
# The slug check compared whole hyphen-separated tokens only, so it dropped all of them.
@pytest.mark.parametrize("title,slug", [
    ("Jane Smith", "janesmith"),
    ("Jane Smith - COO at Acme | LinkedIn", "janesmith/"),
    ("JANE SMITH", "JaneSmith"),
    ("Jane Smith", "janesmith1"),
    ("Jane Smith", "janesmith-26920336"),
    ("Jane Smith", "janesmith."),
    ("Jane Smith", "jane_smith"),
    ("Jane Smith", "jane.smith"),
    ("Jane Smith", "smithjane"),
    ("Jane Smith", "jsmith"),
    ("Jane Smith", "jsmith42"),
    ("Jane Smith", "j-smith"),
    ("Jane Smith", "smithj"),
    ("Jane Smith", "janes"),
    ("Jane Smith", "thejanesmith"),
    ("Jane Smith", "janesmithmba"),
    # Middle names: in the title only, in the slug only, or in both.
    ("Jane Marie Smith", "janesmith"),
    ("Jane Marie Smith", "janemariesmith"),
    ("Jane Marie Smith", "jmsmith"),
    ("Jane M. Smith", "janemsmith"),
    ("Jane Smith", "janemsmith"),
    ("Jane Smith PhD", "janesmith"),
    # Accents, in the title or percent-encoded in the address.
    ("José Núñez", "jose-nunez"),
    ("José Núñez", "josenunez"),
    ("Søren Example", "sorenexample"),
    ("José Núñez", "jos%C3%A9-n%C3%BA%C3%B1ez"),
    ("José Núñez", "jose-sample-consulting"),     # one whole part is enough, as without accents
    ("Jose Nunez", "jos%C3%A9n%C3%BA%C3%B1ez"),
    # Hyphens and apostrophes in a name.
    ("Jane Smith-Roe", "janesmith"),
    ("Jane O'Sample", "janeosample"),
    ("Jane O’Sample", "janeosample"),
    # Two-letter names count when the slug is made of the whole name.
    ("Bo Li", "boli"),
    ("Bo Li", "boli95"),
    ("Jane Li", "janeli"),
    ("Jane Li", "jane-li"),
    # Initials before the full surname: the slug holds a middle initial the title lacks.
    ("Jane Smith", "jbsmith"),
    ("Jane Smith", "jbsmith42"),
    # The long form of a short first name, or the other way round, before the full surname.
    ("Kathy Sample", "katherinesample"),
    ("Matthew Sample", "mattsample"),
    ("Dan Roe", "danielroe"),
    ("Nate Sample", "nathanielqsample"),
    # A lead-in with two name parts after it.
    ("Jane Smith", "drjsmith"),
    ("Jane Smith", "itsjanes"),
    # A name that itself starts with a lead-in.
    ("Theo Sample", "theosample"),
    ("Drew Li", "drewli"),
    # A name with no ASCII form, in an address that spells it the same way.
    ("小明 李白", "%E5%B0%8F%E6%98%8E-1a2b3c4d"),
    # A name with no ASCII form, in an address that spells it the same way.
    ("小明 李白", "%E5%B0%8F%E6%98%8E-1a2b3c4d"),
])
def test_extract_name_keeps_slug_made_of_the_name(title, slug):
    assert cf.extract_name(title, f"https://www.linkedin.com/in/{slug}") is not None


@pytest.mark.parametrize("title,slug", [
    ("Jane Smith", "bobjones"),
    ("Jane Smith", "bob-jones"),
    ("Jane Smith", "bjones"),
    # One shared name, or a wrong initial, inside a joined slug is another person.
    ("Jane Smith", "bobsmith"),
    ("Jane Smith", "bsmith"),
    ("Jane Smith", "janedoe"),
    ("Jane Smith", "bob-smith42"),
    ("Jane Smith-Roe", "bob-van-roe"),
    ("Jane Smith", "janet"),
    ("Jane Smith", "js"),
    ("Jane Smith", "js1234"),
    # Short names inside longer words.
    ("Bo Li", "bobolin"),
    ("Bo Li", "bli"),
    ("Bo Li", "oliviabond"),
    ("Al Roe", "salroebuck"),
    ("Jane Li", "oliverjones"),
    ("Ann Lee", "joannaleeds"),
    ("Dan Roe", "jordanmonroe"),
    ("Dan Roe", "jordanroe"),
    ("Ed Sample", "fredjones"),
    # The same surname after another first name, or after more than two other letters.
    ("Jane Smith", "johnsmith"),
    ("Jane Smith", "jbcsmith"),
    ("Joe Sample", "jimsample"),
    ("Jo Sample", "jonsample"),
    ("Jane Li", "jbli"),
    # A lead-in and one name part: the part alone says nothing about the other name.
    ("Jane Smith", "drsmith"),
    ("Jane Smith", "thesmith"),
    ("Jane Smith", "itsjane"),
    # Initials alone name nobody.
    ("J. S.", "bobjones"),
    # Not a person: a page title over somebody's profile.
    ("Marketing Team", "janedoe"),
    ("Acme Profile", "janesmith"),
    # A name with no ASCII form cannot be matched to an ASCII address.
    ("小明 李白", "janedoe"),
])
def test_extract_name_still_drops_another_persons_slug(title, slug):
    assert cf.extract_name(title, f"https://www.linkedin.com/in/{slug}") is None


@pytest.mark.parametrize("name", [
    "Jane " + "-".join(["ab"] * 14),        # 15 parts: the first count that took minutes
    "Jane " + "-".join(["ab"] * 39),
    "-".join(["jane"] * 20) + " " + "-".join(["smith"] * 20),
    " ".join("-".join("abcdefghij") for _ in range(4)),
])
@pytest.mark.parametrize("slug", ["bobjones", "a" * 100, "jane" * 25, "ab" * 60])
def test_extract_name_with_many_hyphenated_parts_ends_quickly(name, slug):
    """Each part once tried three spellings, so 40 parts meant 3**40 combinations (limit: one second). The match
    runs in a child process with a time limit, so a return of that loop fails, not hangs."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import contact_finder as cf, time; "
            "t = time.perf_counter(); cf.extract_name(sys.argv[2], sys.argv[3]); "
            "sys.exit(time.perf_counter() - t > 1)")
    done = subprocess.run([sys.executable, "-c", code, str(Path(cf.__file__).parent), name,
                           f"https://www.linkedin.com/in/{slug}"], timeout=20)
    assert done.returncode == 0


@pytest.mark.parametrize("url,slug", [
    ("https://www.linkedin.com/in/jos%C3%A9-n%C3%BA%C3%B1ez", "jose nunez"),
    ("https://www.linkedin.com/in/José-Núñez-26920336/", "jose nunez"),
    ("https://www.linkedin.com/in/%E5%B0%8F%E6%98%8E", "小明"),
    ("https://www.linkedin.com/in/jane-smith%2D26920336", "jane smith"),
    ("https://www.linkedin.com/company/acme", ""),
    # Every id at the end goes, an id-like word before the name stays.
    ("https://www.linkedin.com/in/jane-smith-1a2b3c-26920336", "jane smith"),
    ("https://www.linkedin.com/in/26920336-jane-smith", "26920336 jane smith"),
    ("https://www.linkedin.com/in/jane-smith-abc", "jane smith abc"),
    ("https://www.linkedin.com/in/26920336", ""),
])
def test_slug_from_url_decodes_and_folds(url, slug):
    assert cf.slug_from_url(url) == slug


def test_normalize_result_keeps_joined_slug_profile():
    rec = cf.normalize_result({"title": "Jane Smith - COO at Acme | LinkedIn",
                               "url": "https://www.linkedin.com/in/janesmith",
                               "text": "Jane works at Acme."}, "Acme")
    assert (rec["name"], rec["canonical_url"]) == ("Jane Smith", "linkedin.com/in/janesmith")


def test_extract_name_rejects_single_token():
    assert cf.extract_name("Jane", "https://www.linkedin.com/in/jane-doe-1") is None


def test_extract_name_empty():
    assert cf.extract_name("", "https://www.linkedin.com/in/x") is None


# --------------------------------------------------------------------------- #
# parse_reach
# --------------------------------------------------------------------------- #
def test_parse_reach_connections_and_followers():
    got = cf.parse_reach("San Francisco Bay Area  500 connections • 4,011 followers  About")
    assert got == "500 connections, 4,011 followers"


def test_parse_reach_none():
    assert cf.parse_reach("No numbers about the network here.") == ""


# --------------------------------------------------------------------------- #
# company_mentioned - routes candidate vs needs_check
# --------------------------------------------------------------------------- #
def test_company_mentioned_true():
    assert cf.company_mentioned("Head of Operations at Acme AI since 2024", "Acme AI") is True


def test_company_mentioned_current_marker():
    assert cf.company_mentioned("Deployment Strategist - Acme (Current) Jun 2026", "Acme") is True


def test_company_mentioned_false():
    assert cf.company_mentioned("Product manager at some other place", "Acme AI") is False


def test_company_mentioned_ignores_short_tokens():
    # "AI" alone (2 chars) shouldn't cause spurious matches; "acme" must be present.
    assert cf.company_mentioned("I work in AI research broadly", "Acme AI") is False


def test_company_mentioned_rejects_firstname_collision():
    # A person merely NAMED like the company is not a work-context match.
    assert cf.company_mentioned("Acme Johnson is a student at Example University", "Acme") is False


def test_company_mentioned_rejects_different_company_same_prefix():
    # "Acme Sciences" (a different company) must not match target "Acme".
    assert cf.company_mentioned("Founder & CEO, Acme Sciences | molecular biologist", "Acme") is False


# --------------------------------------------------------------------------- #
# runtime token loaders (temp fixtures - never the real profile)
# --------------------------------------------------------------------------- #
def test_load_role_tokens(tmp_path):
    """The role query comes from the Open to Work titles line, the one source the
    scorer also reads (tools/career_scanner/scorer.py _extract_target_titles)."""
    goals = tmp_path / "goals.md"
    goals.write_text(
        "## Target Criteria\n\n"
        "- **Open to Work titles (LinkedIn):** Operations Manager; Program Lead; "
        "Strategy Lead. Every scanner reads this line.\n",
        encoding="utf-8",
    )
    assert cf.load_role_tokens(goals) == "Operations Manager"


def test_load_role_tokens_ignores_a_role_types_list(tmp_path):
    """A "Role types" list is not a source of target titles any more: with no Open to
    Work line the role query is dropped, never read from a second parser."""
    goals = tmp_path / "goals.md"
    goals.write_text(
        "## Target Criteria\n\n**Role types** (ranked):\n"
        "1. Operations Manager / Program Lead at a logistics company (the seat)\n",
        encoding="utf-8",
    )
    assert cf.load_role_tokens(goals) == ""


def test_load_role_tokens_uses_the_scorer_parser(tmp_path, monkeypatch):
    """One parser for target titles: contact_finder must call the scorer's."""
    from career_scanner import scorer  # tools/ is on sys.path once cf is loaded
    goals = tmp_path / "goals.md"
    goals.write_text("anything", encoding="utf-8")
    monkeypatch.setattr(scorer, "_extract_target_titles", lambda text: ["Sentinel Title"])
    assert cf.load_role_tokens(goals) == "Sentinel Title"


def test_load_role_tokens_in_script_mode(tmp_path):
    """/scan-contacts runs contact_finder.py as a script: only tools/ is on sys.path,
    not the repo root. The scorer import must resolve there (a root-relative
    `tools.career_scanner` import raised ModuleNotFoundError in this mode)."""
    import subprocess
    import sys
    goals = tmp_path / "goals.md"
    goals.write_text(
        "## Target Criteria\n\n"
        "- **Open to Work titles (LinkedIn):** Operations Manager; Program Lead.\n",
        encoding="utf-8",
    )
    code = (
        "import sys; from pathlib import Path\n"
        f"sys.path.insert(0, {str(MOD_PATH.parent)!r})\n"
        "import contact_finder\n"
        f"print(contact_finder.load_role_tokens(Path({str(goals)!r})))\n"
    )
    # -I: no PYTHONPATH, no cwd or user site on sys.path, as for a bare script.
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "Operations Manager"


def test_load_role_tokens_missing_file(tmp_path):
    assert cf.load_role_tokens(tmp_path / "nope.md") == ""


def test_load_affinity_tokens(tmp_path):
    profile = tmp_path / "profile.md"
    profile.write_text(
        "### Career Background\n"
        "- **Globex Consulting:** management consultant\n"
        "- **Initech:** operations lead\n"
        "- **Education:** MBA, Example School of Business at Placeholder University; "
        "Bachelor's, Public Policy, Sample College\n",
        encoding="utf-8",
    )
    got = cf.load_affinity_tokens(profile)
    assert "Globex" in got
    assert "Initech" in got
    assert "Placeholder" in got or "Sample" in got
    # Generic education words must not leak in as affinity tokens.
    assert "Public" not in got and "Bachelor" not in got
    assert "Education" not in got and "School" not in got


def test_load_affinity_tokens_ignores_header_field_labels(tmp_path):
    # Regression: the extractor must NOT scoop up profile header/comp field
    # labels (E-Mail, Salary, Flexibility, Equity, English) as "affinities".
    profile = tmp_path / "profile.md"
    profile.write_text(
        "# Profile\n"
        "- **E-Mail:** someone@example.com\n"
        "- **LinkedIn:** https://linkedin.com/in/x\n"
        "## Compensation\n- **Salary expectation:** $x\n- **Flexibility:** yes\n- **Equity:** open\n"
        "## Languages\n- **English:** Native\n"
        "### Career Background\n"
        "- **Globex Consulting:** management consultant\n"
        "- **Initech:** operations lead\n"
        "- **Education:** MBA, Example School at Placeholder University\n",
        encoding="utf-8",
    )
    got = cf.load_affinity_tokens(profile)
    for junk in ("E-Mail", "Salary", "Flexibility", "Equity", "English", "LinkedIn"):
        assert junk not in got
    assert "Globex" in got and "Initech" in got


def test_load_affinity_tokens_missing_file(tmp_path):
    assert cf.load_affinity_tokens(tmp_path / "nope.md") == []


# --------------------------------------------------------------------------- #
# build_queries
# --------------------------------------------------------------------------- #
def test_build_queries_all_layers():
    qs = cf.build_queries("Acme AI", "Deployment Strategist", ["Globex", "Initech"])
    assert len(qs) == 3
    assert all(q.startswith("Acme AI") for q in qs)
    assert any("Deployment Strategist" in q for q in qs)
    assert any("Globex" in q for q in qs)


def test_build_queries_degrades_without_tokens():
    qs = cf.build_queries("Acme AI", "", [])
    assert len(qs) == 1
    assert qs[0].startswith("Acme AI")


# --------------------------------------------------------------------------- #
# normalize_result - end-to-end bucketing
# --------------------------------------------------------------------------- #
def test_normalize_candidate_bucket():
    raw = {
        "title": "Jane Doe - Head of Ops at Acme | LinkedIn",
        "url": "https://www.linkedin.com/in/jane-doe-123?trk=x",
        "text": "Head of Operations at Acme AI. 500 connections. Leading deployment.",
    }
    rec = cf.normalize_result(raw, "Acme AI")
    assert rec["name"] == "Jane Doe"
    assert rec["canonical_url"] == "linkedin.com/in/jane-doe-123"
    assert rec["url"] == "https://www.linkedin.com/in/jane-doe-123"
    assert rec["bucket"] == "candidate"
    assert "500 connections" in rec["reach"]
    assert rec["source_url"].startswith("https://")


def test_normalize_needs_check_when_company_absent():
    raw = {
        "title": "John Roe - Engineer | LinkedIn",
        "url": "https://www.linkedin.com/in/john-roe-9",
        "text": "Software engineer. Interested in distributed systems.",
    }
    rec = cf.normalize_result(raw, "Acme AI")
    assert rec["bucket"] == "needs_check"


def test_normalize_drops_non_profile():
    raw = {"title": "Acme AI", "url": "https://www.linkedin.com/company/acme-ai", "text": "x"}
    assert cf.normalize_result(raw, "Acme AI") is None


def test_normalize_drops_unparseable_name():
    raw = {"title": "LinkedIn Member", "url": "https://www.linkedin.com/in/abc", "text": "Acme AI"}
    assert cf.normalize_result(raw, "Acme AI") is None
