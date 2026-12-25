"""launch_swarm.section_prompt writes the section's check-in cron text, with numbers that keep the
30 minute log rule (item 64aed4d43489: gaps of 43 and 33 minutes in swarm 122226), and the
section's amendments, so a session that opens later does not build the old promise."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch_swarm as ls  # noqa: E402
import swarm_retro as sr  # noqa: E402
import test_launch_swarm as L  # noqa: E402
from test_launch_swarm import run_dir  # noqa: E402,F401  the fixture

BRIEF = "output/swarm-122426/brief.md"
SECTION = ls.Section(id="S1", title="t", moves="speed", owns=None, log_file="data/workstreams/w.md",
                     done_when="d", body="", workarounds="w")


def _fires(field: str, minute: int) -> bool:
    span, step = field.split("/")
    first, last = map(int, span.split("-"))
    return first <= minute <= last and (minute - first) % int(step) == 0


def test_the_largest_gap_of_the_cron_text_is_within_30_minutes():
    """An entry just younger than the write age at one tick is written at the next tick."""
    text = ls.section_prompt(SECTION, "org-1", BRIEF)
    field = re.search(r"CronCreate cron '(\S+) \* \* \* \*'", text).group(1)
    minutes = [m for m in range(60) if _fires(field, m)]
    ticks = {b - a for a, b in zip(minutes, minutes[1:] + [minutes[0] + 60])}
    age = int(re.search(r"is (\d+) minutes old or older", text).group(1))
    assert len(ticks) == 1 and f"every {max(ticks)} minutes" in text
    assert max(ticks) + age <= sr.LOG_GAP_MIN


def test_the_cron_text_reads_the_organizers_name_from_the_brief_at_each_tick():
    cron = next(p for p in ls.section_prompt(SECTION, "org-1", BRIEF).split("\n") if "CronCreate" in p)
    assert f"the 'Organizer:' line of {BRIEF}" in cron and "org-1" not in cron
    assert "| S1:" in cron and SECTION.log_file in cron


def test_a_section_opened_later_gets_its_amendments_in_the_prompt(run_dir, monkeypatch, capsys):  # noqa: F811
    p = L.write_brief(run_dir, L.filled_template())
    old = ls._field(ls.parse_brief(p.read_text()).sections[0].body, "Target")
    (run_dir / sr.AMENDMENTS).write_text(json.dumps(
        {"section": "S1", "field": "Target", "old": old, "new": "the count prints 5", "ref": "RULING Q7"}) + "\n")
    text = ls.section_prompt(SECTION, "org-1", BRIEF, sr.amendments(p))
    assert "Target is now: the count prints 5 [amended, RULING Q7]" in text
    other = ls.Section(**{**SECTION.__dict__, "id": "S2"})
    assert "is now:" not in ls.section_prompt(other, "org-1", BRIEF, sr.amendments(p))


def test_a_launch_puts_the_amendments_in_the_prompt_and_refuses_a_broken_file(run_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: [])
    monkeypatch.setattr(ls, "LEDGER_ROOT", tmp_path)
    p = L.write_brief(run_dir, L.filled_template())
    old = ls._field(ls.parse_brief(p.read_text()).sections[0].body, "Target")
    f = run_dir / sr.AMENDMENTS
    argv = [str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]
    f.write_text(json.dumps({"section": "S1", "field": "Target", "old": old, "new": "prints 5", "ref": "RULING Q7"}) + "\n")
    assert ls.main(argv) == 0
    assert "Target is now: prints 5" in next((run_dir / "prompts").glob("S1-*.txt")).read_text()
    f.write_text("not json\n")
    assert ls.main(argv) == 2
