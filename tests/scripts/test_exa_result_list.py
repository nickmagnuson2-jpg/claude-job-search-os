"""An Exa answer with no list of objects under "results" is a failed search, not "nothing found".

exa_search.py and contact_finder.py each read a missing key as an empty list, so a failed
search looked like a true zero. No test here searches or reads a key file.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import contact_finder  # noqa: E402
import exa_search  # noqa: E402

BAD = [pytest.param(b, id=i) for i, b in {
    "no-key": {}, "null": {"results": None}, "text": {"results": "x"},
    "an-entry-that-is-no-object": {"results": [{"url": "u"}, "x"]},
    "a-list": [{"url": "u"}], "a-null-body": None}.items()]


def _answer(monkeypatch, module, body):
    monkeypatch.setattr(module.urllib.request, "urlopen",
                        lambda req, timeout=45: io.BytesIO(json.dumps(body).encode()))


def _script(monkeypatch, capsys, body):
    """(exit code, printed object) of exa_search.py for one Exa answer."""
    _answer(monkeypatch, exa_search, body)
    monkeypatch.setattr(exa_search, "_load_dotenv", lambda: None)
    monkeypatch.setenv("EXA_API_KEY", "test-key")
    monkeypatch.setattr(sys, "argv", ["exa_search.py", "q"])
    code = 0
    try:
        exa_search.main()
    except SystemExit as e:
        code = e.code
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("body", BAD)
def test_the_script_fails_on_an_answer_without_a_result_list(monkeypatch, capsys, body):
    code, out = _script(monkeypatch, capsys, body)
    assert code == 1 and out["results"] == [] and "no list of objects" in out["error"]


def test_the_script_reports_a_true_zero_as_success(monkeypatch, capsys):
    code, out = _script(monkeypatch, capsys, {"results": []})
    assert (code, out["results"], out["error"]) == (0, [], None)


@pytest.mark.parametrize("body", BAD)
def test_the_contact_search_names_the_failure(monkeypatch, body):
    _answer(monkeypatch, contact_finder, body)
    hits, err = contact_finder.exa_search("q", "test-key", 5)
    assert hits == [] and "no list of objects" in err


@pytest.mark.parametrize("hits", [[], [{"url": "u"}]])
def test_the_contact_search_returns_a_real_list(monkeypatch, hits):
    _answer(monkeypatch, contact_finder, {"results": hits})
    assert contact_finder.exa_search("q", "test-key", 5) == (hits, None)


@pytest.mark.parametrize("tool,limit", [("script", 300), ("contacts", 200)])
@pytest.mark.parametrize("body,shown", [
    ({"error": "quota exceeded"}, "quota exceeded"),
    ({"error": "bad key test-key"}, "bad key [key]"),
    ({"error": "x" * 900}, None),
], ids=["reason", "echoed-key", "long"])
def test_the_error_shows_the_start_of_the_answer(monkeypatch, capsys, tool, limit, body, shown):
    if tool == "script":
        text = _script(monkeypatch, capsys, body)[1]["error"]
    else:
        _answer(monkeypatch, contact_finder, body)
        text = contact_finder.exa_search("q", "test-key", 5)[1]
    assert "test-key" not in text and "x-api-key" not in text
    assert text.split('"results": ', 1)[1] == json.dumps(body).replace("test-key", "[key]")[:limit]
    assert shown is None or shown in text
