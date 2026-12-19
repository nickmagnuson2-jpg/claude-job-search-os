"""The three outreach_status writers find their line through outreach_sends.sends() (Q325 b).

set_status, set_latest_open and insert_row used to read the log's rows with a parser of their
own. Each is handed a sends() that describes the log differently from the file; a writer that
still reads the file itself acts on the file, and these tests fail. Names are placeholders."""
import json
import sys

import pytest

from conftest import TOOLS_DIR

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402
import outreach_status as os_  # noqa: E402

HEAD = ("| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
ROWS = ("| 2026-01-01 | cold-outreach | email | Ann Real | Acme | Hi | Sent | none |\n"
        "| 2026-01-09 | cold-outreach | email | Bo Real | Beta | Hi | Sent | none |\n")


@pytest.fixture
def log(tmp_path):
    p = tmp_path / "outreach-log.md"
    p.write_text(HEAD + ROWS, encoding="utf-8")
    return p


def _fake(line, date, who="Zed Fake", status="Sent"):
    return {"date": date, "skill": "cold-outreach", "channel": "email", "recipient": who,
            "company": "Fakeco", "subject": "x", "status": status, "status_cell": status,
            "source": "outreach-log", "artifact": "none", "_line": line}


@pytest.fixture
def fake_sends(monkeypatch):
    """sends() says line 4 holds Zed Fake (the file says Bo Real); unsent_rows() says nothing."""
    monkeypatch.setattr(osd, "sends", lambda *a, **k: [_fake(4, "2026-01-03")])
    monkeypatch.setattr(osd, "unsent_rows", lambda *a, **k: [])


def test_set_status_writes_the_line_sends_names(log, fake_sends):
    code, out = os_.set_status(log, "Zed Fake", "2026-01-03", None, "Replied")
    assert code == 0, out
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[3].endswith("| Replied | none |") and lines[2].endswith("| Sent | none |")


def test_set_latest_open_writes_the_line_sends_names(log, fake_sends):
    code, out = os_.set_latest_open(log, "Zed Fake", "Replied")
    assert code == 0, out
    assert log.read_text(encoding="utf-8").splitlines()[3].endswith("| Replied | none |")


def test_insert_row_places_the_row_by_the_dates_sends_holds(log, fake_sends):
    values = {"date": "2026-01-05", "skill": "follow-up", "channel": "email", "recipient": "Cy New",
              "company": "Gamma", "summary": "Hello", "status": "Sent", "artifact": "none"}
    new_text, line = os_.insert_row(log.read_text(encoding="utf-8"), values)
    assert line == 5, "sends() holds one row dated 2026-01-03 at line 4, so a 2026-01-05 row follows line 4"


def test_the_writers_still_work_on_the_real_file(log):
    code, out = os_.set_status(log, "Bo Real", "2026-01-09", None, "No reply")
    assert code == 0 and log.read_text(encoding="utf-8").splitlines()[3].endswith("| No reply | none |")
    code, out = os_.set_latest_open(log, "Ann Real", "Replied")
    assert code == 0 and log.read_text(encoding="utf-8").splitlines()[2].endswith("| Replied | none |")
    values = {"date": "2026-01-05", "skill": "follow-up", "channel": "email", "recipient": "Cy New",
              "company": "Gamma", "summary": "Hello", "status": "Sent", "artifact": "none"}
    code, out = os_.append_row(log, values)
    assert code == 0 and out["line"] == 4
    assert "Cy New" in log.read_text(encoding="utf-8").splitlines()[3]


def test_a_row_the_cell_says_sent_is_open_even_if_sends_upgraded_it(log):
    """The writer reads the Status CELL (status_cell), not sends()' reply-upgraded status."""
    code, out = os_.set_latest_open(log, "Ann Real", "Closed")
    assert code == 0, out


def test_the_writers_refuse_a_malformed_table_before_writing(log):
    bad = log.read_text(encoding="utf-8") + "| 2026-01-10 | cold-outreach | email | Dee Short | Acme | Hi |\n"
    log.write_text(bad, encoding="utf-8")
    with pytest.raises(os_.LogError, match="6 columns"):
        os_.set_status(log, "Ann Real", "2026-01-01", None, "Replied")
    with pytest.raises(os_.LogError, match="6 columns"):
        os_.insert_row(bad, {"date": "2026-01-05", "skill": "s", "channel": "email", "recipient": "Cy",
                             "company": "G", "summary": "x", "status": "Sent", "artifact": "none"})
    assert log.read_text(encoding="utf-8") == bad


def test_a_date_not_written_yyyy_mm_dd_is_refused_on_append(log):
    code, out = os_.check_append({"date": "2026-1-5", "skill": "s", "channel": "email",
                                  "recipient": "Cy", "company": "G", "summary": "x",
                                  "status": "Sent", "artifact": "none"})
    assert code == 2 and "YYYY-MM-DD" in out["reason"]


def test_a_query_shows_the_status_cell_as_written(tmp_path):
    p = tmp_path / "outreach-log.md"
    p.write_text(HEAD + "| 2026-01-01 | cold-outreach | email | Ann Real | Acme | Hi | Sent 11:39 AM + resume | none |\n",
                 encoding="utf-8")
    code, res = os_.query_status(p, "Ann Real", None, None, None)
    assert res["matched_rows"][0]["status"] == "Sent 11:39 AM + resume" and res["latest_status"] == "Sent"
