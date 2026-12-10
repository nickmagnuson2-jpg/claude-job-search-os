"""Ashby secondary locations reach the location gate (S2, role-research-1209).

ashby.py read only `location`, so a posting whose primary office is out of the policy and
whose secondary office is in it was cut (run-evidence.md:68: it changed a Gate answer).
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools import ats_board  # noqa: E402
from tools.career_scanner import ashby, scanner  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _job(**kw) -> dict:
    j = {"title": "Deployment Strategist", "location": "Singapore",
         "jobUrl": "https://jobs.ashbyhq.com/example/1", "publishedAt": "2026-12-01"}
    j.update(kw)
    return j


# (secondaryLocations as the API sends it, expected list of strings)
PARSE_CASES = [
    pytest.param([{"location": "San Francisco", "address": {}}], ["San Francisco"], id="one-object"),
    pytest.param([{"location": "San Francisco"}, {"location": "New York"}],
                 ["San Francisco", "New York"], id="two-objects"),
    pytest.param(["Oakland"], ["Oakland"], id="plain-string"),
    pytest.param([], [], id="empty-list"),
    pytest.param(None, [], id="null"),
    pytest.param(_job, [], id="key-absent"),
    pytest.param([{"address": {}}, {"location": ""}, 5], [], id="unusable-entries-dropped"),
]


@pytest.mark.parametrize("raw,expected", PARSE_CASES)
def test_parser_keeps_secondary_locations(monkeypatch, raw, expected):
    job = _job() if raw is _job else _job(secondaryLocations=raw)
    body = json.dumps({"jobs": [job]}).encode()
    monkeypatch.setattr(ashby.urllib.request, "urlopen", lambda req, timeout=30: _Resp(body))
    roles = ashby.fetch_ashby_detailed("example", [])
    assert roles[0]["secondary_locations"] == expected
    comp = ashby.fetch_ashby_with_compensation("example", [])
    assert comp[0]["secondary_locations"] == expected
    # fetch_ashby keeps the shared parser contract exactly (tests/scripts/test_parsers.py).
    from tools.career_scanner import ROLE_KEYS
    assert set(ashby.fetch_ashby("example", [])[0]) == ROLE_KEYS


# (primary, secondary list, passes the gate?) -- policy stubbed: only "San Francisco" passes
GATE_CASES = [
    pytest.param("Singapore", ["San Francisco"], True, id="primary-out-secondary-in-passes"),
    pytest.param("Singapore", ["London"], False, id="both-out-cut"),
    pytest.param("Singapore", [], False, id="no-secondary-out-unchanged"),
    pytest.param("San Francisco", [], True, id="no-secondary-in-unchanged"),
    pytest.param("San Francisco", ["London"], True, id="primary-in-secondary-out-passes"),
    pytest.param("Singapore", None, False, id="secondary-key-none"),
]


@pytest.mark.parametrize("primary,secondary,passes", GATE_CASES)
def test_location_ok(monkeypatch, primary, secondary, passes):
    monkeypatch.setattr(scanner, "geo_ok", lambda loc: loc == "San Francisco")
    role = {"location": primary}
    if secondary is not None:
        role["secondary_locations"] = secondary
    assert scanner.location_ok(role) is passes


@pytest.mark.parametrize("primary,secondary,passes", GATE_CASES)
def test_fetch_gate_uses_secondary(monkeypatch, primary, secondary, passes):
    monkeypatch.setattr(scanner, "geo_ok", lambda loc: loc == "San Francisco")
    role = {"title": "Deployment Strategist", "location": primary, "url": "u"}
    if secondary is not None:
        role["secondary_locations"] = secondary
    monkeypatch.setattr(ashby, "fetch_ashby_detailed", lambda slug, errors=None: [dict(role)])
    cuts: list = []
    kept = scanner.fetch_company_roles({"name": "Example", "ats": "ashby", "slug": "example"},
                                       errors=[], cuts=cuts)
    assert (len(kept) == 1) is passes
    assert (len(cuts) == 0) is passes


# (role, expected substring in the printed line, or None for no "also:" part)
PRINT_CASES = [
    pytest.param({"title": "T", "location": "Singapore", "url": "u",
                  "secondary_locations": ["San Francisco", "New York"]},
                 "also: San Francisco; New York", id="two-secondary"),
    pytest.param({"title": "T", "location": "SF", "url": "u", "secondary_locations": []},
                 None, id="empty"),
    pytest.param({"title": "T", "location": "SF", "url": "u"}, None, id="absent"),
]


@pytest.mark.parametrize("role,want", PRINT_CASES)
def test_ats_board_prints_secondary(role, want):
    line = ats_board.format_line(role)
    if want is None:
        assert "also:" not in line
    else:
        assert want in line
