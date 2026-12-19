"""Q332 b and Codex F1 (afa11b80): every outreach count is a send EVENT from sends().

A different channel on the same day is a separate send event, never merged into the row.
day_check and outreach_metrics report send events only, with no people or recipient counts
(a second matcher is how a consumer came to disagree with sends()). outreach_reply_split
prints its counts when replies are zero. Names are placeholders."""
import json
import subprocess
import sys

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402
import outreach_metrics as om  # noqa: E402

HEAD = ("| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
LOG = HEAD + "| 2026-01-05 | cold-outreach | email | Sam Example | Acme Corp | Hi | Sent | none |\n"
NET_TEXT = ("## Interaction Log\n\n### Sam Example — Acme Corp\n\n"
            "#### 2026-01-05 | text (outbound) | Texted him\n\n")
NET_EMAIL = NET_TEXT.replace("text (outbound)", "email (outbound)")


def test_a_different_channel_on_the_same_day_is_its_own_send():
    got = osd.sends(LOG, NET_TEXT)
    assert [(s["channel"], s["source"]) for s in got] == [
        ("email", "outreach-log"), ("text", "networking.md")]


def test_the_same_channel_still_absorbs():
    assert len(osd.sends(LOG, NET_EMAIL)) == 1


def test_a_text_never_absorbs_into_an_adjacent_day_email_row():
    log = LOG.replace("2026-01-05", "2026-01-06")
    assert len(osd.sends(log, NET_TEXT)) == 2


def _day_check(tmp_path, net):
    write_fixture(tmp_path, "data/outreach-log.md", LOG)
    write_fixture(tmp_path, "data/networking.md", net)
    r = subprocess.run([sys.executable, str(TOOLS_DIR / "day_check.py"), "--repo-root", str(tmp_path),
                        "--target-date", "2026-01-05", "--json"],
                       capture_output=True, text=True, encoding="utf-8")
    return json.loads(r.stdout)["counts"]["sends"]


def test_day_check_counts_send_events_for_one_person_in_one_day(tmp_path):
    assert _day_check(tmp_path, NET_TEXT) == {"today": 2, "week": 2}


def test_day_check_has_no_people_counter():
    import day_check
    assert not hasattr(day_check, "count_people")


def test_outreach_metrics_reports_events_not_people():
    out = om.compute(LOG + "| 2026-01-06 | follow-up | email | Sam | Acme Corp | Hi | Sent | none |\n",
                     "", [], __import__("datetime").date(2026, 1, 7))
    assert out["totals"]["touches"] == 2
    assert "distinct_recipients" not in out["totals"]
    assert "reach" not in out


def test_reply_split_prints_its_counts_when_there_are_no_replies(tmp_path):
    write_fixture(tmp_path, "data/outreach-log.md", LOG)
    write_fixture(tmp_path, "data/networking.md", NET_EMAIL)
    r = subprocess.run([sys.executable, str(TOOLS_DIR / "outreach_reply_split.py"),
                        "--repo-root", str(tmp_path), "--mature-before", "2026-01-07"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "sends 1 email sends 1" in r.stdout
