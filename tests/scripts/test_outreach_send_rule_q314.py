"""Q314 b: the four P0s at 5744c7da, as failing-first tests of the one send rule.

3213.F1 a blank company is not a wildcard; 3213.F2 the reply split reads canonical_status;
3215.F1 scorer_eval reads sends(), so an absorbed two-way entry is a reply; 3215.F2 the
same company spelled two ways ("Acme" / "Acme Corp") is one company. Placeholders only.
Also: the greedy-order steal (3215.F4) and the placeholder company (3215.F3).
"""
import re
import subprocess
import sys

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import outreach_sends as osd  # noqa: E402

HEAD = "# Outreach Log\n\n| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"


def _row(date, who, co, status, ch="email", skill="cold-outreach"):
    return f"| {date} | {skill} | {ch} | {who} | {co} | Hi | {status} | none |\n"


def _net(heading, *entries):
    return "## Interaction Log\n### " + heading + "\n" + "".join(f"#### {e}\n" for e in entries)


def test_blank_company_matches_nothing():                      # 3213.F1
    log = HEAD + _row("2026-01-07", "Ann Lo", "", "Sent")
    net = _net("Ann Lo — Kappa", "2026-01-07 | email (outbound) | Hi")
    assert len(osd.sends(log, net)) == 2
    log = HEAD + _row("2026-01-07", "Ann Lo", "Iota", "Sent")
    net = _net("Ann Lo", "2026-01-07 | email (outbound) | Hi")
    assert len(osd.sends(log, net)) == 2
    log = HEAD + _row("2026-01-07", "Ann Lo", "—", "Sent")      # 3215.F3 placeholder is blank
    net = _net("Ann Lo — Iota", "2026-01-07 | email (outbound) | Hi")
    assert len(osd.sends(log, net)) == 2


def test_same_company_spelled_two_ways_is_one_company():       # 3215.F2
    for a, b in [("Acme", "Acme Corp"), ("Acme", "Acme (BrandX)"), ("Acme Inc", "Acme")]:
        log = HEAD + _row("2026-01-07", "Ann Lo", a, "Sent")
        net = _net(f"Ann Lo — {b}", "2026-01-07 | email (two-way) | Hi")
        got = osd.sends(log, net)
        assert len(got) == 1 and got[0]["status"] == "Replied", (a, b)
    assert not osd.same_company("Acme", "Acme Labs")


def test_reply_split_buckets_a_noted_status(tmp_path):         # 3213.F2
    write_fixture(tmp_path, "data/outreach-log.md",
                  HEAD + _row("2026-01-05", "Ann Lo", "Iota", "Replied, call set"))
    write_fixture(tmp_path, "data/networking.md", _net("Ann Lo — Iota", "2026-01-05 | email (outbound) | Hi",
                                                    "2026-01-06 | email (inbound) | ok"))
    r = subprocess.run([sys.executable, str(TOOLS_DIR / "outreach_reply_split.py"), "--repo-root",
                        str(tmp_path), "--mature-before", "2026-01-31"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "{'Replied': 1}" in r.stdout, r.stdout


def test_scorer_eval_labels_an_absorbed_two_way_reply_positive(tmp_path):   # 3215.F1
    import scorer_eval
    write_fixture(tmp_path, "data/outreach-log.md", HEAD + _row("2026-01-07", "Ann Lo", "Iota", "Sent"))
    write_fixture(tmp_path, "data/networking.md", _net("Ann Lo — Iota", "2026-01-07 | email (two-way) | Hi"))
    rows = scorer_eval.resolve_contact_outcomes(tmp_path)
    assert [(r["entity"], r["label"]) for r in rows] == [("Ann Lo", scorer_eval.POSITIVE)]


def test_same_day_pair_is_not_stolen_by_an_adjacent_row():     # 3215.F4
    log = HEAD + _row("2026-01-07", "Ann Lo", "Iota", "Sent") + _row("2026-01-08", "Ann Lo", "Iota", "Sent")
    net = _net("Ann Lo — Iota", "2026-01-08 | email (two-way) | Hi")
    got = {s["date"]: s["status"] for s in osd.sends(log, net)}
    assert got == {"2026-01-07": "Sent", "2026-01-08": "Replied"}


def test_same_contact_blank_company_matches_nothing():
    """Q322 a: not another blank, not a populated company, not even the identical name."""
    assert not osd.same_contact("Ann Lo", "", "Ann Lo", "")
    assert not osd.same_contact("Ann Lo", "—", "Ann Lo", "—")
    assert not osd.same_contact("Ann Lo", "", "Ann Lo", "Acme")
    assert osd.same_contact("Ann Lo", "Acme", "Ann Lo-Smith", "Acme Corp")
    assert osd.same_contact("Ann Lo", "Acme", "Ann Lo", "Acme (BrandX)")
    assert osd.same_contact("Ann Lo", "Acme (BrandX)", "Ann Lo", "BrandX")
    assert not osd.same_contact("Ann Lo", "Acme", "Ann Lo", "Acme Labs")
