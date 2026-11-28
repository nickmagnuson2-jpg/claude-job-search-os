"""tools/swarm_watch.py: the org's watch of every live section's newest log heading.

Before this tool the org copied a watch script into each run's folder with typed DAYS and
LABELS (watch1127, watch1128, watch1129). The properties under test:
  * a heading from an earlier run for the same label does not count after --since
    (the planted positive control the S10 brief names);
  * the heading pattern comes from workstream_write.py's own format, so a change there
    reaches the watch without a second copy;
  * labels come from the brief's `### S<n>:` headings, and S1 never claims an S10 heading;
  * a live label past its threshold is STALE and exits 1; an idle one is not.
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import swarm_watch as sw  # noqa: E402
import workstream_write as ww  # noqa: E402

BRIEF = """# Run

## Sections
### S1: first | moves: speed
### S2: second | moves: speed
### S10: tenth | moves: speed
"""


def _heading(stamp: str, title: str) -> str:
    # Built with the writer's own format, so the fixture is what the writer would append.
    return ww.HEADING_FMT.format(stamp=stamp, title=title)


def _ws(tmp_path: Path, lines: list[str], name: str = "orchestration.md") -> Path:
    d = tmp_path / "workstreams"
    d.mkdir(exist_ok=True)
    (d / name).write_text("# Orchestration\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return d


def test_labels_come_from_brief_section_headings():
    assert sw.section_labels(BRIEF) == ["S1", "S2", "S10"]


def test_earlier_run_heading_does_not_count_after_since(tmp_path):
    """Positive control: S2's only heading is from the earlier run, so it reads as NONE."""
    d = _ws(tmp_path, [
        _heading("2026-11-27 23:10", "S2: earlier run, same label"),
        _heading("2026-11-28 12:30", "S1: this run"),
    ])
    since = datetime(2026, 11, 28, 12, 0)
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1", "S2", "S10"], since)
    assert "S2" not in latest
    assert latest["S1"].ts == datetime(2026, 11, 28, 12, 30)
    # Same file with an earlier --since: the earlier-run heading does count.
    latest_all = sw.latest_headings(sorted(d.glob("*.md")), ["S1", "S2"], datetime(2026, 11, 27))
    assert latest_all["S2"].ts == datetime(2026, 11, 27, 23, 10)


def test_s1_does_not_claim_an_s10_heading(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", "S10: tenth lane")])
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1", "S10"], datetime(2026, 11, 28))
    assert "S1" not in latest
    assert latest["S10"].title.startswith("S10:")


def test_newest_heading_wins_across_files(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:10", "S1: older")], "a.md")
    _ws(tmp_path, [_heading("2026-11-28 12:40", "S1: newer")], "b.md")
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].file == "b.md"
    assert latest["S1"].ts == datetime(2026, 11, 28, 12, 40)


def test_heading_pattern_follows_the_writer_format(monkeypatch, tmp_path):
    """A change to the writer's format changes what the watch reads: no second copy to drift."""
    monkeypatch.setattr(ww, "HEADING_FMT", "## {stamp} via writer | {title}")
    d = _ws(tmp_path, ["## 2026-11-28 12:30 via writer | S1: new format",
                       "## 2026-11-28 12:40 by `date` | S1: old format"])
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].ts == datetime(2026, 11, 28, 12, 30)


def test_body_text_naming_a_label_is_not_a_heading(tmp_path):
    d = _ws(tmp_path, ["- note: | S1: mentioned in a body line 2026-11-28 12:50"])
    assert sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28)) == {}


def test_classify_stale_live_and_idle():
    now = datetime(2026, 11, 28, 13, 0)
    latest = {
        "S1": sw.Heading(datetime(2026, 11, 28, 12, 45), "o.md", "S1: fresh"),
        "S2": sw.Heading(datetime(2026, 11, 28, 12, 20), "o.md", "S2: old"),
        "ORG 9f": sw.Heading(datetime(2026, 11, 28, 12, 20), "o.md", "ORG 9f: old"),
    }
    rows = sw.classify(latest, ["S1", "S2", "S10"], live={"S1", "S2"}, org_labels=["ORG 9f"],
                       now=now, stale_min=30, org_stale_min=45)
    flags = {r["label"]: r["flag"] for r in rows}
    assert flags == {"S1": "ok", "S2": "STALE", "S10": "idle-none", "ORG 9f": "ok"}
    # At exactly the threshold the label is stale (watch1129 used >=).
    rows = sw.classify(latest, ["S1"], live={"S1"}, org_labels=[], now=datetime(2026, 11, 28, 13, 15),
                       stale_min=30, org_stale_min=45)
    assert rows[0]["flag"] == "STALE"


def test_live_label_with_no_heading_is_stale():
    rows = sw.classify({}, ["S1"], live={"S1"}, org_labels=[], now=datetime(2026, 11, 28, 13, 0),
                       stale_min=30, org_stale_min=45)
    assert rows[0]["flag"] == "STALE" and rows[0]["ts"] is None


def test_capacity_last_row(tmp_path):
    p = tmp_path / "cap.tsv"
    p.write_text("time\tmem\n2026-11-28 12:00:00\t41\n2026-11-28 12:02:00\t38\n", encoding="utf-8")
    assert sw.capacity_last_row(p) == {"time": "2026-11-28 12:02:00", "mem": "38"}
    assert sw.capacity_last_row(tmp_path / "missing.tsv") is None
    (tmp_path / "hdr.tsv").write_text("time\tmem\n", encoding="utf-8")
    assert sw.capacity_last_row(tmp_path / "hdr.tsv") is None


def _run(*args):
    return subprocess.run([sys.executable, str(TOOLS / "swarm_watch.py"), *args],
                          capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})


def test_cli_json_exit_1_on_stale_and_since_required(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text(BRIEF, encoding="utf-8")
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", "S1: this run")])
    r = _run("--brief", str(brief), "--workstreams", str(d), "--no-suite", "--json")
    assert r.returncode == 2  # --since is required: no default that admits an earlier run
    r = _run("--brief", str(brief), "--workstreams", str(d), "--no-suite", "--json",
             "--since", "2026-11-28 12:00", "--now", "2026-11-28 12:40", "--live", "S1", "S2")
    out = json.loads(r.stdout)
    assert r.returncode == 1, r.stderr
    flags = {row["label"]: row["flag"] for row in out["labels"]}
    assert flags["S1"] == "ok" and flags["S2"] == "STALE" and flags["S10"] == "idle-none"
    r = _run("--brief", str(brief), "--workstreams", str(d), "--no-suite", "--json",
             "--since", "2026-11-28 12:00", "--now", "2026-11-28 12:40", "--live", "S1")
    assert r.returncode == 0, r.stdout + r.stderr


def test_cli_unknown_live_label_is_a_usage_error(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text(BRIEF, encoding="utf-8")
    d = _ws(tmp_path, [])
    r = _run("--brief", str(brief), "--workstreams", str(d), "--no-suite",
             "--since", "2026-11-28 12:00", "--live", "S7")
    assert r.returncode == 2
    assert "S7" in r.stdout + r.stderr
