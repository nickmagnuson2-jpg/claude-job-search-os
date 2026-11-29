"""One location classifier for both gates (scan-drops-1106, 2026-11-06).

Until this branch the role gate (`scanner.geo_ok`) dropped real San Francisco roles:
"SF", "SF, CA", "NYC / SF", "Hybrid (3 days in SF)" all failed because only the
substring "san francisco" counted, and "San Francisco, Palo Alto" failed because any
Peninsula town anywhere in a multi-office string dropped the role. Found by Grok review
(941.F2, F3) and confirmed by running geo_ok on main.

`company_scorer.location_band` classifies a location string once. The company gate
(`geo_gate`) and the role gate (`geo_ok`) each map that band to their own policy, so the
two cannot drift: the company gate penalises the Peninsula, the role gate drops it.
Remote-only is dropped by both gates (goals.md hard filter; Nick, 2026-11-06, which
reversed a same-day "pass, flagged"). A location that also names SF passes.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tools.career_scanner.company_scorer import geo_gate, is_peninsula, location_band  # noqa: E402
from tools.career_scanner.scanner import geo_ok  # noqa: E402


@pytest.mark.parametrize("loc", [
    "SF", "SF, CA", "sf", "NYC / SF", "Hybrid (3 days in SF)", "San Francisco, Palo Alto",
    "Palo Alto; San Francisco", "San Francisco, CA", "San Francisco Bay Area",
    "New York; San Francisco", "San Francisco or Remote", "Remote - San Francisco",
    "San Francisco, California, United States", "SAN FRANCISCO", "New York | SF",
    "Austin, TX or San Francisco, CA", "San Mateo / San Francisco",
])
def test_an_sf_office_anywhere_is_sf(loc):
    assert location_band(loc) == "home"
    assert geo_ok(loc) is True
    assert geo_gate(loc)["band"] == "home"
    assert geo_gate(loc)["excluded"] is False


@pytest.mark.parametrize("loc", [
    "Palo Alto, CA", "San Mateo", "South San Francisco, CA", "Redwood City, CA",
    "South San Francisco", "Mountain View; Sunnyvale", "San Jose, CA",
])
def test_peninsula_only_is_peninsula_and_the_role_gate_drops_it(loc):
    assert location_band(loc) == "nearby"
    assert geo_ok(loc) is False
    assert is_peninsula(loc) is True
    g = geo_gate(loc)
    assert g["band"] == "nearby" and g["excluded"] is False and g["penalty"] == 0.6


def test_south_san_francisco_alongside_sf_is_sf():
    assert location_band("South San Francisco, CA / San Francisco, CA") == "home"


@pytest.mark.parametrize("loc", ["SFO", "SFDC", "Transfer team", "asf"])
def test_sf_must_be_a_whole_word(loc):
    assert location_band(loc) != "home"


@pytest.mark.parametrize("loc", ["Remote", "Remote (US)", "remote - united states", "Fully remote"])
def test_remote_only_is_its_own_band_and_both_gates_drop_it(loc):
    assert location_band(loc) == "remote"
    assert geo_ok(loc) is False
    g = geo_gate(loc)
    assert g["band"] == "remote" and g["excluded"] is True


def test_remote_with_a_peninsula_office_is_peninsula():
    # A Peninsula office is named, so it is not a remote-only seat.
    assert location_band("Remote or Palo Alto, CA") == "nearby"


@pytest.mark.parametrize("loc", ["Oakland, California", "Berkeley", "Bay Area"])
def test_bay_passes_both(loc):
    assert location_band(loc) == "region"
    assert geo_ok(loc) is True
    assert geo_gate(loc)["band"] == "region"


@pytest.mark.parametrize("loc", ["Austin, Texas", "New York, NY", "London, UK", "CA"])
def test_outside_is_excluded(loc):
    assert location_band(loc) == "excluded"
    assert geo_ok(loc) is False
    assert geo_gate(loc)["excluded"] is True


@pytest.mark.parametrize("loc", ["", "   ", None])
def test_unknown_is_unknown(loc):
    assert location_band(loc) == "unknown"
    assert geo_ok(loc or "") is True


def test_is_peninsula_is_false_when_sf_is_also_listed():
    assert is_peninsula("San Francisco, Palo Alto") is False


# ---------- review r1 (Codex F2 / Grok F4) ----------

@pytest.mark.parametrize("loc", ["South-San Francisco, CA", "South–San Francisco"])
def test_hyphenated_south_san_francisco_is_peninsula(loc):
    assert location_band(loc) == "nearby"


@pytest.mark.parametrize("loc", ["S.F.", "S.F., CA", "Hybrid, S.F."])
def test_dotted_sf_is_sf(loc):
    assert location_band(loc) == "home"


# ---------- review r2 (Codex F2 / Grok F1) ----------

@pytest.mark.parametrize("loc", ["South, San Francisco", "South S.F.", "South-S.F.", "south  ,  san francisco"])
def test_punctuated_south_san_francisco_is_peninsula(loc):
    assert location_band(loc) == "nearby"


@pytest.mark.parametrize("loc", ["Austin, San Francisco", "San Francisco, CA", "S.F.", "NYC / SF"])
def test_offices_split_by_commas_still_find_sf(loc):
    assert location_band(loc) == "home"


# --- band codes are the user's, not one city's (S1 2026-11-29) ----------------------------
# location_band returns home | nearby | region | remote | excluded | unknown. A value written
# under the old codes (sf, peninsula, bay: a company queue row, an inbox drip) still reads.

from tools.career_scanner import company_scorer as cs  # noqa: E402


@pytest.mark.parametrize("old,new", [("sf", "home"), ("peninsula", "nearby"), ("bay", "region"),
                                     ("home", "home"), ("remote", "remote"),
                                     ("excluded", "excluded"), ("unknown", "unknown")])
def test_an_old_written_band_reads_as_the_new_code(old, new):
    assert cs.band_code(old) == new


def test_an_unrecognised_written_band_is_none():
    assert cs.band_code("lunar") is None and cs.band_code(None) is None


def test_every_band_location_band_returns_has_a_company_gate_row():
    assert set(cs.BANDS) == set(cs._COMPANY_GATE)


@pytest.mark.parametrize("written,label", [("bay", "[region, not home]"), ("region", "[region, not home]"),
                                           ("peninsula", "[nearby town]"), ("sf", None),
                                           ("home", None), ("remote", "[remote]")])
def test_the_inbox_drip_labels_old_and_new_bands_alike(written, label):
    from tools.agent_collect import render_inbox_block
    block = render_inbox_block({"entity": "company", "preset": "lane-a"},
                               [{"name": "Acme AI", "description": "x", "score": 5,
                                 "geo_flag": written != "home" and written != "sf",
                                 "geo_band": written}], "2026-11-29")
    line = block.splitlines()[-1]
    if label is None:
        assert "[" not in line.split("(score 5)")[1]
    else:
        assert label in line
