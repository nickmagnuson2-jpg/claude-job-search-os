"""The location policy comes from the user's data/location.yaml (owner rulings G1, G2,
2026-11-28; repo-anonymize.md).

A New York user's roles are listed under a New York policy; with no policy every location
passes and the scan says so; a malformed policy stops the scan instead of guessing. Every
policy here is a fixture.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tools.career_scanner import company_scorer as cs  # noqa: E402
from tools.career_scanner.scanner import geo_ok  # noqa: E402

FIX = REPO / "tests/fixtures/location"


@pytest.fixture
def policy(monkeypatch):
    def use(path):
        monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(path))
        cs._CACHE.clear()
    yield use
    cs._CACHE.clear()


@pytest.mark.parametrize("loc,band,role_ok", [
    ("New York, NY", "home", True), ("NYC", "home", True), ("Brooklyn, NY", "home", True),
    ("N.Y.C.", "home", True), ("San Francisco / New York", "home", True),
    ("Jersey City, NJ", "nearby", False), ("Long Island, NY", "region", True),
    ("San Francisco, CA", "excluded", False), ("Remote - US", "remote", False), ("", "unknown", True),
])
def test_a_new_york_policy_lists_new_york_roles(policy, loc, band, role_ok):
    policy(FIX / "nyc-policy.yaml")
    assert cs.location_band(loc) == band
    assert geo_ok(loc) is role_ok


@pytest.mark.parametrize("loc", ["New York, NY", "San Francisco, CA", "Remote", "Jersey City, NJ",
                                 "Boston, MA", ""])
def test_no_policy_file_passes_every_location_and_says_so(policy, tmp_path, loc):
    policy(tmp_path / "absent.yaml")
    assert cs.location_band(loc) == "unknown"
    assert geo_ok(loc) is True
    assert cs.geo_gate(loc)["excluded"] is False
    assert "no location filter set" in cs.location_filter_note()


def test_a_policy_file_clears_the_note(policy):
    policy(FIX / "nyc-policy.yaml")
    assert cs.location_filter_note() == ""


@pytest.mark.parametrize("text,why", [
    ("home: {}\n", "home.terms"),
    ("nearby: [a]\n", "home.terms"),
    ("home: {terms: [nyc]}\nremote: keep\n", "remote: drop or pass"),
    ("home: {terms: [nyc]}\ncity: x\n", "unknown key"),
    ("home: {terms: [nyc, '']}\n", "non-empty"),
    ("home: {terms: nyc}\n", "list"),
    ("home: [\n", "while parsing"),
    ("- a\n", "mapping"),
])
def test_a_malformed_policy_is_an_error_never_a_pass(policy, tmp_path, text, why):
    p = tmp_path / "location.yaml"
    p.write_text(text)
    policy(p)
    with pytest.raises(cs.LocationConfigError, match=why.replace("(", r"\(")):
        cs.location_band("New York, NY")


def test_an_edited_policy_is_reread(policy, tmp_path):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [boston]}\n")
    policy(p)
    assert cs.location_band("Boston, MA") == "home"
    p.write_text("home: {terms: [chicago]}\n")
    os.utime(p, ns=(p.stat().st_mtime_ns + 10**9,) * 2)
    assert cs.location_band("Boston, MA") == "excluded"


def test_not_after_stops_a_home_match(policy):
    policy(FIX / "sf-policy.yaml")
    assert cs.location_band("South San Francisco, CA") == "nearby"
    assert cs.location_band("South San Francisco / San Francisco") == "home"


def test_the_example_template_is_a_valid_policy():
    pol = cs.load_policy(REPO / "examples/data/location.yaml")
    assert pol is not None and pol.home and pol.remote == "drop"


# ---------------------------------------------------------------- scan_jobs assess, end to end

AD = {"title": "Data Analyst", "company": "Acme Markets", "location": "New York, NY",
      "url": "https://jobs.example.com/1", "description": "SQL and dashboards."}


def assess(root, env_policy=None):
    env = {k: v for k, v in os.environ.items() if k != cs.LOCATION_CONFIG_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    if env_policy:
        env[cs.LOCATION_CONFIG_ENV] = str(env_policy)
    r = subprocess.run([sys.executable, str(REPO / "tools/scan_jobs.py"), "assess",
                        "--repo-root", str(root)], input=json.dumps([AD]),
                       capture_output=True, text=True, env=env)
    return r, json.loads(r.stdout or "{}")


def scan_root(tmp_path, policy_text=None):
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "data/goals.md").write_text("# Goals\n")
    if policy_text is not None:
        (root / "data/location.yaml").write_text(policy_text)
    return root


def _row(out):
    return (out.get("new") or out.get("cached") or [{}])[0]


def test_scan_reads_the_scanned_repos_policy(tmp_path):
    root = scan_root(tmp_path, (FIX / "nyc-policy.yaml").read_text())
    r, out = assess(root)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _row(out).get("status") == "listed"
    assert out["location_filter"].startswith("policy ")


def test_scan_under_the_sf_policy_excludes_the_same_role(tmp_path):
    root = scan_root(tmp_path, (FIX / "sf-policy.yaml").read_text())
    r, out = assess(root)
    assert _row(out).get("status") == "excluded"


def test_scan_with_no_policy_lists_it_and_prints_the_note(tmp_path):
    r, out = assess(scan_root(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert _row(out).get("status") == "listed"
    assert "no location filter set" in out["location_filter"]


def test_scan_refuses_a_malformed_policy(tmp_path):
    r, out = assess(scan_root(tmp_path, "home: {}\n"))
    assert r.returncode != 0
    assert "bad_location_config" in r.stdout + r.stderr


def test_load_policy_of_an_absent_file_is_none(tmp_path):
    assert cs.load_policy(tmp_path / "absent.yaml") is None


def test_aliases_must_be_a_mapping(policy, tmp_path):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [nyc], aliases: [n.y.c.]}\n")
    policy(p)
    with pytest.raises(cs.LocationConfigError, match="aliases"):
        cs.location_band("NYC")


def test_the_policy_is_read_once_until_the_file_changes(policy, tmp_path, monkeypatch):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [boston]}\n")
    policy(p)
    calls = []
    real = cs.load_policy
    monkeypatch.setattr(cs, "load_policy", lambda path=None: calls.append(path) or real(path))
    for _ in range(3):
        cs.location_band("Boston, MA")
    assert len(calls) == 1
    q = tmp_path / "other.yaml"
    q.write_text("home: {terms: [chicago]}\n")
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(q))   # not policy(): that clears the cache
    assert cs.location_band("Chicago") == "home"
    cs.location_band("Boston, MA")
    assert len(cs._CACHE) == 1


@pytest.mark.parametrize("text,loc,band", [
    ("home: {terms: ['washington, dc']}\n", "Washington, DC", "home"),          # 1747.F1 (item 8)
    ("home: {terms: [winston-salem]}\n", "Winston-Salem, NC", "home"),
    ("home: {terms: [dc], aliases: {'d.c.': dc}}\n", "Washington D.C.", "home"),
])
def test_policy_terms_are_normalised_like_locations(policy, tmp_path, text, loc, band):
    p = tmp_path / "location.yaml"
    p.write_text(text)
    policy(p)
    assert cs.location_band(loc) == band


def test_an_unknown_key_under_home_is_an_error(policy, tmp_path):         # 1747.F2 (item 8)
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [sf], alias: {'s.f.': sf}}\n")
    policy(p)
    with pytest.raises(cs.LocationConfigError, match="alias"):
        cs.location_band("SF")


def test_scan_rules_version_changes_with_the_location_policy(tmp_path, monkeypatch):  # 1752.F2 (item 9)
    sys.path.insert(0, str(REPO / "tools"))
    import scan_jobs
    root = scan_root(tmp_path, "home: {terms: [boston]}\n")
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(root / "data/location.yaml"))
    before = scan_jobs.rules_version(root)
    (root / "data/location.yaml").write_text("home: {terms: [chicago]}\n")
    assert scan_jobs.rules_version(root) != before


# ---------------------------------------------------------------- review round 2 (S2, 2026-11-28; org 1e ruling 14:05)

def _pol(tmp_path, body):
    p = tmp_path / "loc.yaml"
    p.write_text(body)
    return cs.load_policy(p)


def test_alias_and_region_terms_match_whole_words_only(tmp_path):          # r2 1353 G3 F2, F3
    pol = _pol(tmp_path, "home:\n  terms: [new york]\n  aliases: {ny: new york}\nregion: [ny]\n")
    assert cs.location_band("NYC", pol) == "excluded"          # not 'new yorkc', not home by accident
    assert cs.location_band("NY", pol) == "home"
    assert cs.location_band("Sunnyvale, CA", pol) == "excluded"
    pol2 = _pol(tmp_path, "home:\n  terms: [new york]\nnearby: [rye]\n")
    assert cs.location_band("Rye, NY", pol2) == "nearby"
    assert cs.location_band("Ryegate, VT", pol2) == "excluded"


def test_a_home_term_ending_in_a_period_matches(tmp_path):               # r2 1353 G3 F4, G1 F4
    pol = _pol(tmp_path, "home:\n  terms: [washington d.c.]\n")
    assert cs.location_band("Washington D.C.", pol) == "home"
    assert cs.location_band("Washington D.C. (hybrid)", pol) == "home"


def test_an_alias_is_not_rewritten_inside_a_longer_word():                # r3 1416 G4 F2, G3 F1
    assert cs._alias_re("ny").sub("new york", "nyc") == "nyc"
    assert cs._alias_re("ny").sub("new york", "ny 10001") == "new york 10001"


# --- remote: pass (S1 2026-11-29) ------------------------------------------------------------
# A user who wants remote-only roles says `remote: pass`: the role gate lists them and the
# company gate keeps a remote company, flagged. `drop` (the default) is unchanged.

@pytest.mark.parametrize("loc", ["Remote", "Remote - US", "Fully remote", "Anywhere"])
def test_remote_pass_lists_remote_only_roles(policy, tmp_path, loc):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [nyc, new york]}\nremote: pass\n")
    policy(p)
    assert cs.location_band(loc) == "remote"
    assert geo_ok(loc) is True
    g = cs.geo_gate(loc)
    assert g["pass"] is True and g["excluded"] is False and g["flag"] is True


def test_remote_pass_still_drops_an_office_outside_the_policy(policy, tmp_path):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [nyc]}\nremote: pass\n")
    policy(p)
    assert cs.location_band("San Francisco, CA") == "excluded"
    assert geo_ok("San Francisco, CA") is False


def test_remote_drop_is_still_the_default(policy, tmp_path):
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [nyc]}\n")
    policy(p)
    assert cs.current_policy().remote == "drop"
    assert geo_ok("Remote") is False and cs.geo_gate("Remote")["excluded"] is True


# --- /setup-goals writes data/location.yaml through the loader (O5, S1 2026-11-29) ------------

SCORER = REPO / "tools/career_scanner/company_scorer.py"


def _write(root, *args):
    r = subprocess.run([sys.executable, str(SCORER), "write-location", "--repo-root", str(root),
                        *args], capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.returncode, (json.loads(r.stdout) if r.stdout.strip().startswith("{") else None), r


NY = ["--home", "new york", "--home", "nyc", "--home", "brooklyn", "--alias", "n.y.c.=nyc",
      "--nearby", "jersey city", "--region", "long island", "--remote", "drop",
      "--check", "New York, NY", "--check", "San Francisco, CA", "--check", "Remote"]


def test_a_new_york_answer_writes_a_policy_that_bands_new_york_home(tmp_path, policy):
    (tmp_path / "data").mkdir()
    code, out, r = _write(tmp_path, *NY)
    assert code == 0, r.stderr
    path = tmp_path / "data/location.yaml"
    assert out["written"] == str(path)
    assert out["checks"] == {"New York, NY": "home", "San Francisco, CA": "excluded",
                             "Remote": "remote"}
    policy(path)                                   # the scan's own loader reads it back
    assert cs.location_band("Brooklyn, NY") == "home"
    assert cs.location_band("N.Y.C.") == "home"
    assert cs.location_band("San Francisco, CA") == "excluded"
    assert geo_ok("Jersey City, NJ") is False and geo_ok("Long Island, NY") is True


def test_an_existing_policy_is_not_replaced_without_replace(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/location.yaml").write_text("home: {terms: [boston]}\n")
    code, out, _ = _write(tmp_path, *NY)
    assert code == 1 and out["refused"].startswith("data/location.yaml exists")
    assert (tmp_path / "data/location.yaml").read_text() == "home: {terms: [boston]}\n"
    code, out, _ = _write(tmp_path, *NY, "--replace")
    assert code == 0 and out["checks"]["New York, NY"] == "home"


def test_a_policy_the_loader_refuses_is_never_written(tmp_path):
    (tmp_path / "data").mkdir()
    code, out, _ = _write(tmp_path, "--nearby", "jersey city")       # no home term
    assert code == 2 and "home.terms" in out["error"]
    assert not (tmp_path / "data/location.yaml").exists()
    assert not list((tmp_path / "data").glob("*.tmp"))


def test_setup_goals_may_run_its_location_writer():
    # Fable r1 2045.F11: Step 5b runs the writer through Bash, and the skill's allowed-tools
    # granted only Read and Write(data/goals.md), so the step could not run.
    import re as _re
    skill = (REPO / ".claude/skills/setup-goals/SKILL.md").read_text(encoding="utf-8")
    front = skill.split("\n---", 1)[0]
    allowed = _re.search(r"^allowed-tools:(.*)$", front, _re.M).group(1)
    cmd = "PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location"
    assert cmd in skill
    grants = [g.strip() for g in allowed.split(",")]
    assert "Bash" in grants or any(
        g.startswith("Bash(") and cmd.startswith(g[5:].rstrip(")").rstrip("*").rstrip(":"))
        for g in grants), allowed


def test_an_alias_without_an_equals_sign_is_refused(tmp_path):
    # Fable r1 2045.F9: a mistyped --alias was dropped and the run still exited 0.
    (tmp_path / "data").mkdir()
    code, out, _ = _write(tmp_path, "--home", "nyc", "--alias", "n.y.c.")
    assert code == 2 and "--alias" in out["error"] and "=" in out["error"]
    assert not (tmp_path / "data/location.yaml").exists()



def test_write_location_creates_data_and_omits_empty_keys(tmp_path):
    # mutation survivors (S1 7161c0a6): mkdir of data/, and the aliases / not_after lines
    code, out, r = _write(tmp_path, "--home", "nyc")
    assert code == 0, r.stderr
    text = (tmp_path / "data/location.yaml").read_text()
    assert "aliases:" not in text and "not_after:" not in text


def test_write_location_writes_not_after_and_the_loader_applies_it(tmp_path, policy):
    (tmp_path / "data").mkdir()
    code, out, _ = _write(tmp_path, "--home", "san francisco", "--not-after", "south",
                          "--nearby", "south san francisco", "--check", "South San Francisco, CA")
    assert code == 0
    assert "not_after:" in (tmp_path / "data/location.yaml").read_text()
    assert out["checks"]["South San Francisco, CA"] == "nearby"
