"""exa_search.py --include-domains passes Exa's includeDomains (S2, role-research-1209).

The 2026-11-21 role-research method's first query is limited to ATS domains
(output/overnight-112126/brief.md:99); the wrapper had no domain filter.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import exa_search  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# (argv after the query, expected includeDomains, or None when the key must be absent)
CASES = [
    pytest.param([], None, id="absent-by-default"),
    pytest.param(["--include-domains", "jobs.ashbyhq.com"], ["jobs.ashbyhq.com"], id="one"),
    pytest.param(["--include-domains", "jobs.ashbyhq.com,jobs.lever.co"],
                 ["jobs.ashbyhq.com", "jobs.lever.co"], id="comma-list"),
    pytest.param(["--include-domains", " jobs.ashbyhq.com , jobs.lever.co ,"],
                 ["jobs.ashbyhq.com", "jobs.lever.co"], id="spaces-and-trailing-comma"),
    pytest.param(["--include-domains", ""], None, id="empty-string"),
    pytest.param(["--include-domains=wellfound.com"], ["wellfound.com"], id="equals-form"),
]


@pytest.mark.parametrize("extra,expected", CASES)
def test_include_domains_in_request_body(monkeypatch, capsys, extra, expected):
    sent = {}

    def fake_urlopen(req, timeout=45):
        sent["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp(json.dumps({"results": []}).encode())

    monkeypatch.setenv("EXA_API_KEY", "test-key")
    monkeypatch.setattr(exa_search.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sys, "argv", ["exa_search.py", "chief of staff", *extra])
    exa_search.main()
    out = json.loads(capsys.readouterr().out)
    assert out["error"] is None
    if expected is None:
        assert "includeDomains" not in sent["body"]
    else:
        assert sent["body"]["includeDomains"] == expected
    assert sent["body"]["query"] == "chief of staff"
