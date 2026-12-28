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
import fcntl
import json
import re
import pytest
import os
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


# --- mutation r1 survivors (2026-11-28): branch spots, wrappers and main() -------------------

def test_duplicate_section_headings_give_one_label():
    assert sw.section_labels("## Sections\n### S1: a\n### S2: b\n### S1: again\n") == ["S1", "S2"]


def test_labels_follow_the_launcher_parser():
    """Grok r1 F2: commented-out sections do not count; L lanes do; only the Sections block."""
    text = ("# Run\n### S98: outside the Sections block\n<!--\n### S99: parked | moves: speed\n-->\n"
            "## Sections\n### L1: load | moves: speed\n### S1: first | moves: speed\n## Org work\n")
    assert sw.section_labels(text) == ["L1", "S1"]


def test_stamp_pattern_follows_the_writer_format(monkeypatch, tmp_path):
    """Grok r1 F4: the stamp regex comes from STAMP_FMT, not a second copy."""
    monkeypatch.setattr(ww, "STAMP_FMT", "%Y-%m-%d %H:%M:%S")
    d = _ws(tmp_path, ["## 2026-11-28 12:30:05 by `date` | S1: with seconds"])
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].ts == datetime(2026, 11, 28, 12, 30, 5)


def test_an_impossible_stamp_is_reported_not_fatal(tmp_path):
    """Grok r1 F3: one bad heading must not kill the watch."""
    d = _ws(tmp_path, [_heading("2026-13-40 99:99", "S1: bad stamp"), _heading("2026-11-28 12:30", "S1: good")])
    bad = []
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28), bad=bad)
    assert latest["S1"].title == "S1: good"
    assert bad == ["orchestration.md:3"]


def test_cli_live_with_no_ids_is_a_usage_error(tmp_path):
    """Grok r1 F1: `--live` with nothing after it used to make every lane idle, exit 0."""
    d = _ws(tmp_path, [])
    r = _run("--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--no-suite", "--json",
             "--since", "2026-11-28 12:00", "--live")
    assert r.returncode == 2


def test_cli_since_filters_an_earlier_run_heading(tmp_path):
    """Grok r1 F5: the CLI itself passes --since through (planted earlier-run heading for S2)."""
    d = _ws(tmp_path, [_heading("2026-11-27 23:50", "S2: earlier run"), _heading("2026-11-28 12:30", "S1: this run")])
    args = ["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--no-suite", "--json",
            "--now", "2026-11-28 12:40", "--live", "S1", "S2"]
    r = _run(*args, "--since", "2026-11-28 12:00")
    rows = {x["label"]: x for x in json.loads(r.stdout)["labels"]}
    assert r.returncode == 1 and rows["S2"]["flag"] == "STALE" and rows["S2"]["ts"] is None
    r = _run(*args, "--since", "2026-11-27 23:00")
    rows = {x["label"]: x for x in json.loads(r.stdout)["labels"]}
    assert rows["S2"]["ts"] == "2026-11-27 23:50"


def test_no_labels_reads_nothing(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", ": empty label")])
    assert sw.latest_headings(sorted(d.glob("*.md")), [], datetime(2026, 11, 28)) == {}


def test_unreadable_file_is_skipped(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", "S1: good")], "b.md")
    (d / "a.md").mkdir()  # a directory named *.md: read_text raises, the file is skipped
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].file == "b.md"


def test_an_older_heading_later_in_the_file_does_not_replace_a_newer_one(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:40", "S1: newer"), _heading("2026-11-28 12:10", "S1: older")])
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].title == "S1: newer"


def test_main_checkout_is_vault_paths_answer():
    """One definition: swarm_watch asks vault_paths.main_checkout (test_main_checkout_single_source)."""
    import vault_paths
    want = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                          capture_output=True, text=True, cwd=TOOLS).stdout.strip()
    assert sw.main_checkout() == vault_paths.main_checkout(TOOLS.parent) == Path(want).parent

def _brief(tmp_path):
    p = tmp_path / "brief.md"
    p.write_text(BRIEF, encoding="utf-8")
    return p


def test_main_text_output(monkeypatch, tmp_path, capsys):
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", "S1: this run")])
    cap = tmp_path / "cap.tsv"
    cap.write_text("time\tmem\n2026-11-28 12:38:00\t44\n", encoding="utf-8")
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 1, "state": "held", "detail": {"status": "held"}})
    monkeypatch.setattr(sw, "mutation_runs", lambda root: {"runs": [], "asked": 2, "unread": []})
    rc = sw.main(["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
                  "--now", "2026-11-28 12:40", "--live", "S1", "--capacity", str(cap), "--all"])
    out = capsys.readouterr().out.splitlines()
    assert rc == 0
    assert out[0].split()[:5] == ["S1", "12:30", "10", "min", "ok"] and "S1: this run" in out[0]
    assert out[1].split() == ["S2", "NONE", "idle-none"]
    assert out[3:5] == ["suite: going, has not named itself yet", "mutation: none going in 2 folders, 0 not read"]
    assert out[5] == f"capacity: 2026-11-28 12:38:00\t44 ({sw.capacity_note(cap)})"
    assert out[6].startswith("since 2026-11-28 12:00  now 2026-11-28 12:40")


def test_main_text_without_suite_or_capacity(monkeypatch, tmp_path, capsys):
    d = _ws(tmp_path, [])
    monkeypatch.setattr(sw, "suite_status", lambda root: (_ for _ in ()).throw(AssertionError("called")))
    sw.main(["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
             "--now", "2026-11-28 12:40", "--no-suite"])
    out = capsys.readouterr().out
    assert "suite:" not in out and "mutation:" not in out and "capacity:" not in out


def test_main_missing_capacity_file_says_so(tmp_path, capsys):
    d = _ws(tmp_path, [])
    sw.main(["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
             "--no-suite", "--capacity", str(tmp_path / "none.tsv")])
    assert f"capacity: no data row in {tmp_path / 'none.tsv'}" in capsys.readouterr().out


@pytest.mark.parametrize("brief_text", [None, "# no sections here\n"])
def test_main_bad_brief_is_a_usage_error(tmp_path, brief_text):
    p = tmp_path / "brief.md"
    if brief_text is not None:
        p.write_text(brief_text, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        sw.main(["--brief", str(p), "--workstreams", str(tmp_path), "--since", "2026-11-28 12:00", "--no-suite"])
    assert e.value.code == 2


def test_age_is_not_rounded_twice():
    """2.53 min printed with no decimals is 3, as the org's watch prints it; round(2.53, 1) = 2.5 printed is 2."""
    h = {"S1": sw.Heading(datetime(2026, 11, 28, 12, 0, 0), "o.md", "S1: x")}
    rows = sw.classify(h, ["S1"], live={"S1"}, org_labels=[], now=datetime(2026, 11, 28, 12, 2, 31, 800000),
                       stale_min=30, org_stale_min=45)
    assert f"{rows[0]['age_min']:5.0f}".strip() == "3"


# --- Fable r2 F2/F3 (2026-11-28): the lock the watch asks is the lock run holds ---------------

def test_suite_status_passes_the_callers_environment(monkeypatch, tmp_path):
    """F2: a JOBSEARCH_LOCK_DIR override must reach suite_record.py status, or the watch
    probes another lock and prints free while a suite runs. GIT_* is not passed on."""
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw.get("env") or {})
        return subprocess.CompletedProcess(cmd, 0, '{"status": "free"}', "")
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path))
    monkeypatch.setenv("GIT_DIR", "/nowhere")
    monkeypatch.setattr(sw.subprocess, "run", fake_run)
    sw.suite_status(REPO_ROOT)
    assert seen.get("JOBSEARCH_LOCK_DIR") == str(tmp_path)
    assert seen.get("PYTHONIOENCODING") == "utf-8"
    assert "GIT_DIR" not in seen


def test_suite_status_real_lock_answers_free_or_held():
    """F3: rc 2 (lock not found) is not an acceptable answer from this repo."""
    s = sw.suite_status(REPO_ROOT)
    assert s["rc"] in (0, 1), s
    assert s["detail"]["status"] == s["state"]


def test_a_crashed_status_call_is_an_error_not_held(monkeypatch):
    """F3: a traceback exits 1 too; only a JSON 'held' answer reads as held."""
    monkeypatch.setattr(sw.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, "", "Traceback (most recent call last):\n  ImportError: x"))
    s = sw.suite_status(REPO_ROOT)
    assert s["state"] == "error"
    monkeypatch.setattr(sw.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, '{"status": "held", "branch": "b"}', ""))
    assert sw.suite_status(REPO_ROOT)["state"] == "held"


# --- mutation r2 survivors on ffea7c5d (2026-11-28) ------------------------------------------

def _fake_status(monkeypatch, rc, out):
    monkeypatch.setattr(sw.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, rc, out, ""))
    return sw.suite_status(REPO_ROOT)


def test_suite_status_states(monkeypatch):
    assert _fake_status(monkeypatch, 0, '{"status": "free"}')["state"] == "free"
    assert _fake_status(monkeypatch, 0, "not json")["state"] == "error"
    assert _fake_status(monkeypatch, 0, '{"status": "held"}')["state"] == "error"
    assert _fake_status(monkeypatch, 1, '{"status": "free"}')["state"] == "error"
    assert _fake_status(monkeypatch, 2, '{"status": "error", "code": "git_error"}')["state"] == "lock not found"
    assert _fake_status(monkeypatch, 3, "")["state"] == "error"


def test_stamp_regex_refuses_a_directive_it_has_no_pattern_for():
    with pytest.raises(ValueError):
        sw.stamp_regex("%Y-%m-%d %I:%M %p")
    assert re.fullmatch(sw.stamp_regex("%Y-%m-%d %H:%M"), "2026-11-28 12:30")


def test_bad_stamps_without_a_bad_list_are_still_skipped(tmp_path):
    d = _ws(tmp_path, [_heading("2026-13-40 99:99", "S1: bad"), _heading("2026-11-28 12:30", "S1: good")])
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].title == "S1: good"


def test_main_text_names_bad_stamps_and_json_lists_them(tmp_path, capsys):
    d = _ws(tmp_path, [_heading("2026-13-40 99:99", "S1: bad"), _heading("2026-11-28 12:30", "S1: good")])
    args = ["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
            "--now", "2026-11-28 12:40", "--no-suite", "--live", "S1", "--all"]
    sw.main(args)
    assert "bad heading stamps (skipped): orchestration.md:3" in capsys.readouterr().out
    sw.main(args + ["--json"])
    assert json.loads(capsys.readouterr().out)["bad_headings"] == ["orchestration.md:3"]
    (tmp_path / "clean").mkdir()
    d2 = _ws(tmp_path / "clean", [_heading("2026-11-28 12:30", "S1: good")])
    sw.main(["--brief", str(_brief(tmp_path)), "--workstreams", str(d2), "--since", "2026-11-28 12:00",
             "--now", "2026-11-28 12:40", "--no-suite", "--live", "S1"])
    assert "bad heading stamps" not in capsys.readouterr().out


# --- coverage review 6759ed85, Grok 9.F2 (org 1e ruling): reprinted counts name their scope ----

def test_reprinted_capacity_counts_say_where_their_population_is(tmp_path, capsys):
    d = _ws(tmp_path, [])
    cap = tmp_path / "cap.tsv"
    cap.write_text("time\tmem_free_min_pct\tload1\tload5\tclaude_sessions\tpytest_procs\tmutation_procs\n"
                   "2026-11-28 12:38:00\t44\t1.00\t1.00\t7\t2\t1\n", encoding="utf-8")
    args = ["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
            "--now", "2026-11-28 12:40", "--no-suite", "--capacity", str(cap)]
    sw.main(args)
    out = capsys.readouterr().out
    line = [l for l in out.splitlines() if l.startswith("capacity:")][0]
    assert f"from {cap}" in line and "population is in the probe's scope line, not shown" in line
    sw.main(args + ["--json"])
    note = json.loads(capsys.readouterr().out)["capacity_note"]
    assert str(cap) in note and "population is in the probe's scope line, not shown" in note


def test_a_short_last_capacity_row_is_flagged_not_truncated(tmp_path, capsys):
    """Fable coverage F4: zip() dropped the trailing columns of a short row silently."""
    p = tmp_path / "cap.tsv"
    p.write_text("time\tmem\tclaude_sessions\n2026-11-28 12:38:00\t44\n", encoding="utf-8")
    row = sw.capacity_last_row(p)
    assert row["_error"] == "last row has 2 fields, header has 3"
    d = _ws(tmp_path, [])
    sw.main(["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
             "--no-suite", "--capacity", str(p)])
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("capacity:")][0]
    # The exact flag line: the fallback branch would print the same words plus the population note.
    assert line == f"capacity: last row has 2 fields, header has 3 ({p})"


def test_imports_as_part_of_the_tools_package():
    """Grok last round 14.F1 (P0): the module-level sys.path.insert is needed when a caller
    imports the tool as a package (python3 -c "import tools.swarm_watch" from the repo root), which
    test_shared_module_package_import.py does but mutation_check never maps here. Dropping the
    line must fail this file too, so the mutant is killed, not allowlisted as equivalent."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", "import tools.swarm_watch"], cwd=REPO_ROOT,
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-600:]


# --- U1 (swarm-120126 L7c): the tick writes the org heartbeat itself -------------------------
# Before: the org's cron prose said `echo "$(date ...) <org>" > org-heartbeat.txt`, a hand step a
# tick could skip, and the standby takes over when that file is older than 45 minutes.

HB_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \S+ (?P<org>.+)\n$")


def _hb_args(tmp_path, *extra):
    d = _ws(tmp_path, [])
    return ["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
            "--no-suite", *extra]


def test_heartbeat_written_to_every_path_with_the_org_id(tmp_path, capsys):
    a, b = tmp_path / "run" / "org-heartbeat.txt", tmp_path / "old" / "org-heartbeat.txt"
    a.parent.mkdir(), b.parent.mkdir()
    b.write_text("2026-11-29 01:00:00 PST someone else\n", encoding="utf-8")
    sw.main(_hb_args(tmp_path, "--heartbeat", str(a), "--heartbeat", str(b),
                     "--org-id", "job-search-xx [abc123] ORG 0000"))
    for p in (a, b):
        m = HB_RE.match(p.read_text(encoding="utf-8"))
        assert m and m.group("org") == "job-search-xx [abc123] ORG 0000"
    # the stamp is the real clock, not --now and not the old content
    stamp = datetime.strptime(a.read_text()[:19], "%Y-%m-%d %H:%M:%S")
    assert abs((datetime.now() - stamp).total_seconds()) < 120
    assert sorted(x.name for x in a.parent.iterdir()) == ["org-heartbeat.txt"]  # no temp file left


def test_heartbeat_is_written_even_when_a_section_is_stale(tmp_path):
    hb = tmp_path / "hb.txt"
    rc = sw.main(_hb_args(tmp_path, "--heartbeat", str(hb), "--org-id", "ORG t"))
    assert rc == 1  # every section is live with no heading: STALE
    assert HB_RE.match(hb.read_text(encoding="utf-8"))


def test_heartbeat_without_org_id_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        sw.main(_hb_args(tmp_path, "--heartbeat", str(tmp_path / "hb.txt")))
    assert e.value.code == 2
    assert "--heartbeat needs --org-id" in capsys.readouterr().err
    assert not (tmp_path / "hb.txt").exists()


def test_heartbeat_write_failure_exits_2_and_names_the_path(tmp_path, capsys):
    bad = tmp_path / "no-such-dir" / "hb.txt"
    rc = sw.main(_hb_args(tmp_path, "--heartbeat", str(bad), "--org-id", "ORG t"))
    assert rc == 2
    assert f"heartbeat not written: {bad}" in capsys.readouterr().err


def test_no_heartbeat_flag_writes_nothing(tmp_path):
    args = _hb_args(tmp_path)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    sw.main(args)
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


# --- U2 (swarm-120126 L7c): heavy processes shown in the tick -----------------------------------
# Before: the cron prose said "ps for mutation_check, suite and codex_verify processes", typed by
# hand each tick. Display only: the suite lock's authority stays suite_record.py status.

PS = """  101   01:02:03 /usr/bin/python3 tools/mutation_check.py tools/facts.py --max-hours 2
  102      05:00 python3 /x/tools/suite_record.py run --branch kb-1201
  103      00:10 /usr/bin/grep mutation_check.py
  104      00:20 python3 tools/codex_verify.py --bar
  105      00:30 vim notes_about_mutation_check.py.md
  106      00:40 python3 -m pytest -q tests/scripts
  107      02:21 /opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/Resources/Python.app/Contents/MacOS/Python tools/codex_verify.py --model fable
  108      00:03 timeout 1200 python3 tools/mutation_check.py tools/x.py
"""


def test_heavy_processes_matches_script_argv_not_any_mention():
    rows = sw.heavy_processes(PS)
    assert [(r["pid"], r["kind"]) for r in rows] == [
        (101, "mutation_check"), (102, "suite_record"), (104, "codex_verify"),
        (107, "codex_verify"), (108, "mutation_check")]  # 107: macOS argv0 'Python'
    assert rows[0]["etime"] == "01:02:03" and "tools/facts.py" in rows[0]["command"]


def test_processes_flag_prints_them_and_json_carries_them(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sw, "_ps_output", lambda: PS)
    sw.main(_hb_args(tmp_path, "--processes"))
    out = capsys.readouterr().out
    assert "mutation_check" not in out and "suite_record" not in out     # their locks answer
    assert "proc: 107 codex_verify 02:21  tools/codex_verify.py --model fable" in out
    sw.main(_hb_args(tmp_path, "--processes", "--json"))
    assert [r["pid"] for r in json.loads(capsys.readouterr().out)["processes"]] == [104, 107]


def test_without_processes_flag_ps_is_not_called(tmp_path, capsys, monkeypatch):
    def boom():
        raise AssertionError("ps called")
    monkeypatch.setattr(sw, "_ps_output", boom)
    sw.main(_hb_args(tmp_path, "--json"))
    assert json.loads(capsys.readouterr().out)["processes"] is None


# --- U3 (swarm-120126 L7c): finished sections drop out of the tick ------------------------------
# Org ruling 2026-12-01: finished = newest heading '<X>: DONE...' or a close-out entry, or --done X;
# --all shows everything. A finished section is never STALE (no chase of a closed lane).

def _done_ws(tmp_path):
    return _ws(tmp_path, [
        _heading("2026-11-28 12:10", "S1: DONE, branch READY"),
        _heading("2026-11-28 12:10", "S2: close-out: lessons written, crons deleted"),
        _heading("2026-11-28 12:10", "S10: unit 3 committed; not done yet"),
    ])


def _args(tmp_path, d, *extra):
    return ["--brief", str(_brief(tmp_path)), "--workstreams", str(d), "--since", "2026-11-28 12:00",
            "--now", "2026-11-28 13:30", "--no-suite", *extra]


def test_done_and_closeout_headings_are_hidden_and_not_stale(tmp_path, capsys):
    d = _done_ws(tmp_path)
    rc = sw.main(_args(tmp_path, d, "--json"))
    out = json.loads(capsys.readouterr().out)
    assert [r["label"] for r in out["labels"]] == ["S10"]
    assert out["finished"] == ["S1", "S2"]
    assert rc == 1  # S10 is 80 minutes old and live: STALE; S1/S2 do not count


def test_all_shows_finished_rows_flagged_done(tmp_path, capsys):
    d = _done_ws(tmp_path)
    sw.main(_args(tmp_path, d, "--json", "--all"))
    flags = {r["label"]: r["flag"] for r in json.loads(capsys.readouterr().out)["labels"]}
    assert flags == {"S1": "done", "S2": "done", "S10": "STALE"}


def test_done_flag_marks_a_section_finished_whatever_its_heading(tmp_path, capsys):
    d = _done_ws(tmp_path)
    st = tmp_path / "org-watch.md"
    rc = sw.main(_args(tmp_path, d, "--done", "S10", "--write-state", str(st)))
    out = st.read_text(encoding="utf-8")  # a clean tick prints nothing; the state file has the view
    assert rc == 0 and not [l for l in out.splitlines() if l.startswith("S10 ")]
    assert "finished (hidden, --all shows): S1 S2 S10" in out


def test_done_flag_with_unknown_label_is_a_usage_error(tmp_path, capsys):
    d = _done_ws(tmp_path)
    with pytest.raises(SystemExit) as e:
        sw.main(_args(tmp_path, d, "--done", "S99"))
    assert e.value.code == 2
    assert "--done names labels not in the brief: S99" in capsys.readouterr().err


def test_the_word_done_later_in_a_title_does_not_finish_a_section(tmp_path, capsys):
    d = _ws(tmp_path, [_heading("2026-11-28 12:10", "S1: unit 2 done; unit 3 next")])
    sw.main(_args(tmp_path, d, "--json"))
    assert json.loads(capsys.readouterr().out)["finished"] == []


# --- U4 (swarm-120126 L7c): the tick writes a generated org-watch file --------------------------

def test_write_state_holds_the_same_text_view_as_stdout(tmp_path, capsys):
    d = _done_ws(tmp_path)
    st = tmp_path / "org-watch.md"
    sw.main(_args(tmp_path, d, "--write-state", str(st)))
    out = capsys.readouterr().out.strip("\n").splitlines()
    body = st.read_text(encoding="utf-8")
    assert body.startswith(sw.STATE_BANNER)
    block = body.split("```\n", 1)[1].rsplit("\n```", 1)[0].splitlines()
    assert block == out and any(l.startswith("S10 ") for l in block)
    assert [x.name for x in tmp_path.iterdir() if x.name.startswith(".")] == []


def test_write_state_with_json_still_writes_the_text_view(tmp_path, capsys):
    d = _done_ws(tmp_path)
    st = tmp_path / "org-watch.md"
    sw.main(_args(tmp_path, d, "--json", "--write-state", str(st)))
    json.loads(capsys.readouterr().out)  # stdout stays pure JSON
    assert "finished (hidden, --all shows): S1 S2" in st.read_text(encoding="utf-8")


def test_write_state_refuses_org_state_md(tmp_path, capsys):
    d = _done_ws(tmp_path)
    target = tmp_path / "org-state.md"
    target.write_text("the org's own notes\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        sw.main(_args(tmp_path, d, "--write-state", str(target)))
    assert e.value.code == 2 and "never writes org-state.md" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == "the org's own notes\n"


def test_write_state_failure_exits_2(tmp_path, capsys):
    d = _done_ws(tmp_path)
    rc = sw.main(_args(tmp_path, d, "--write-state", str(tmp_path / "missing" / "org-watch.md")))
    assert rc == 2 and "state not written:" in capsys.readouterr().err


# --- U5 (swarm-120126 L7c): a section added mid-run through brief_write is watched -------------
# The brief's Sections block is the one section list (brief One definition line); a lane added with
# brief_write add-section must reach the tick with no second list to edit.

def test_a_section_added_by_brief_write_is_watched(tmp_path, capsys):
    import argparse
    import brief_write as bw
    text = BRIEF + "\n## Org work\n\n- org notes\n"
    new = bw.edit_section(text, argparse.Namespace(id="L8", title="mid-run lane", moves="speed",
                                                   field=[("Log file", "orchestration.md")]),
                          replace=False)
    assert sw.section_labels(new) == ["S1", "S2", "S10", "L8"]
    brief = tmp_path / "brief.md"
    brief.write_text(new, encoding="utf-8")
    d = _ws(tmp_path, [_heading("2026-11-28 13:20", "L8: started mid-run")])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00",
                  "--now", "2026-11-28 13:30", "--no-suite", "--live", "L8", "--json"])
    rows = {r["label"]: r for r in json.loads(capsys.readouterr().out)["labels"]}
    assert rc == 0 and rows["L8"]["flag"] == "ok" and rows["L8"]["title"] == "L8: started mid-run"


# --- U7 (swarm-120126 L7c): --closeout checks the brief's three close-out steps -----------------
# (1) a lessons row for the session in output/lessons-<swarm>/lessons.jsonl, (2) its saved folder
# has a README, (3) no capacity_probe / mutation_check / suite_record / codex_verify left running.

def _closeout_run(tmp_path):
    run = tmp_path / "output" / "swarm-120126"
    (run / "saved" / "job-search-aa-111111").mkdir(parents=True)
    (run / "saved" / "job-search-aa-111111" / "README.md").write_text("- x.py: a probe\n", encoding="utf-8")
    (run / "saved" / "job-search-bb-222222").mkdir(parents=True)  # no README
    les = tmp_path / "output" / "lessons-1201"
    les.mkdir(parents=True)
    rows = [{"session": "job-search-aa-111111", "lesson": "x" * 20}, {"session": "job-search-aa-1111110", "lesson": "y" * 20}]
    (les / "lessons.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    brief = run / "brief.md"
    brief.write_text(BRIEF, encoding="utf-8")
    return run, brief


def test_lessons_path_comes_from_the_run_folder_name(tmp_path):
    assert sw.default_lessons_path(tmp_path / "output" / "swarm-120126") == tmp_path / "output" / "lessons-1201" / "lessons.jsonl"
    assert sw.default_lessons_path(tmp_path / "output" / "swarm-112926b") == tmp_path / "output" / "lessons-1129b" / "lessons.jsonl"


def test_closeout_reports_each_step_per_session(tmp_path, capsys, monkeypatch):
    run, brief = _closeout_run(tmp_path)
    monkeypatch.setattr(sw, "_ps_output", lambda: "")
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 0, "state": "free", "detail": {}})
    d = _ws(tmp_path, [])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00", "--no-suite",
                  "--done", "S1", "S2", "S10", "--closeout", "job-search-aa-111111", "job-search-bb-222222", "--json"])
    out = json.loads(capsys.readouterr().out)["closeout"]
    by = {r["session"]: r for r in out["sessions"]}
    assert {k: v for k, v in by["job-search-aa-111111"].items() if k != "info"} == {
        "session": "job-search-aa-111111", "lessons": 1, "saved_readme": True, "ok": True}
    assert by["job-search-bb-222222"]["lessons"] == 0 and by["job-search-bb-222222"]["saved_readme"] is False
    assert out["processes_left"] == [] and out["ok"] is False
    assert rc == 1


def test_closeout_fails_while_a_heavy_process_or_probe_runs(tmp_path, capsys, monkeypatch):
    run, brief = _closeout_run(tmp_path)
    monkeypatch.setattr(sw, "_ps_output", lambda: "  301   00:05 python3 tools/capacity_probe.py --every 60\n")
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 0, "state": "free", "detail": {}})
    d = _ws(tmp_path, [])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00", "--no-suite",
                  "--done", "S1", "S2", "S10", "--closeout", "job-search-aa-111111"])
    text = capsys.readouterr().out
    assert rc == 1
    assert "closeout: job-search-aa-111111 lessons 1 readme yes ok" in text
    assert "closeout: processes left: 301 capacity_probe" in text and "closeout: FAIL" in text


def test_closeout_all_clear_exits_0(tmp_path, capsys, monkeypatch):
    run, brief = _closeout_run(tmp_path)
    monkeypatch.setattr(sw, "_ps_output", lambda: "")
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 0, "state": "free", "detail": {}})
    d = _ws(tmp_path, [])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00", "--no-suite",
                  "--done", "S1", "S2", "S10", "--closeout", "job-search-aa-111111"])
    assert rc == 0 and "closeout: OK" in capsys.readouterr().out


def test_closeout_counts_lessons_and_readme_under_old_form_aliases(tmp_path, capsys, monkeypatch):
    """U8: rows written under an old-form key ('job-search-aa-L4') are matched through KEY=ALIAS,
    never by editing the append-only file."""
    run, brief = _closeout_run(tmp_path)
    les = tmp_path / "output" / "lessons-1201" / "lessons.jsonl"
    les.write_text(les.read_text() + json.dumps({"session": "job-search-cc-L4", "lesson": "z" * 20}) + "\n")
    (run / "saved" / "job-search-cc-L4").mkdir()
    (run / "saved" / "job-search-cc-L4" / "README.md").write_text("- y\n")
    monkeypatch.setattr(sw, "_ps_output", lambda: "")
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 0, "state": "free", "detail": {}})
    d = _ws(tmp_path, [])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00", "--no-suite",
                  "--done", "S1", "S2", "S10", "--closeout", "job-search-cc-333333=job-search-cc-L4", "--json"])
    (row,) = json.loads(capsys.readouterr().out)["closeout"]["sessions"]
    row.pop("info", None)
    assert row == {"session": "job-search-cc-333333", "aliases": ["job-search-cc-L4"], "lessons": 1,
                   "saved_readme": True, "ok": True}
    assert rc == 0



# --- U9 (swarm-120126 L7c): Fable run 2171 fixes F1, F3, F4, F5, F9, F10 ----------------------

@pytest.mark.parametrize("title,finished", [
    ("S1: DONE, branch READY", True),
    ("S1: close-out: lessons written", True),
    ("S1: Close-out entry", True),
    ("S1: Done-when check passes on main", False),   # 2171.F1
    ("S1: done with unit 2, unit 3 next", False),     # 2171.F1
    ("S1: unit 2 done", False),
])
def test_finished_needs_upper_case_done_or_close_out(title, finished):
    h = sw.Heading(datetime(2026, 11, 28, 12, 10), "orchestration.md", title)
    assert (sw.finished_labels({"S1": h}, ["S1"], []) == ["S1"]) is finished


def _co(tmp_path, monkeypatch, capsys, ps="", suite_state="free", extra=(), fresh=True):
    if fresh:
        _closeout_run(tmp_path)
    run = tmp_path / "output" / "swarm-120126"
    brief = run / "brief.md"
    monkeypatch.setattr(sw, "_ps_output", lambda: ps)
    monkeypatch.setattr(sw, "suite_status", lambda root: {"rc": 0 if suite_state == "free" else 1,
                                                          "state": suite_state, "detail": {}})
    d = _ws(tmp_path, [])
    rc = sw.main(["--brief", str(brief), "--workstreams", str(d), "--since", "2026-11-28 12:00",
                  "--no-suite", "--done", "S1", "S2", "S10", "--closeout", "job-search-aa-111111", *extra])
    return rc, capsys.readouterr().out, run


def test_closeout_fails_while_the_suite_lock_is_held_with_no_suite_record_process(tmp_path, monkeypatch, capsys):
    """2171.F3: a suite's pytest can outlive suite_record.py while holding the lock; ps shows no
    suite_record, so the lock itself is asked."""
    rc, out, _ = _co(tmp_path, monkeypatch, capsys, suite_state="held")
    assert rc == 1 and "closeout: suite lock held" in out and "closeout: FAIL" in out


def test_closeout_fails_when_the_suite_lock_cannot_be_read(tmp_path, monkeypatch, capsys):
    rc, out, _ = _co(tmp_path, monkeypatch, capsys, suite_state="error")
    assert rc == 1 and "closeout: suite lock error" in out


def test_closeout_fails_when_ps_fails(tmp_path, monkeypatch, capsys):
    """2171.F5: a failed ps is not an empty process table."""
    rc, out, _ = _co(tmp_path, monkeypatch, capsys, ps=None)
    assert rc == 1 and "closeout: processes left: ps failed" in out


def test_processes_flag_says_ps_failed(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sw, "_ps_output", lambda: None)
    sw.main(_hb_args(tmp_path, "--processes"))
    assert "proc: ps failed" in capsys.readouterr().out
    sw.main(_hb_args(tmp_path, "--processes", "--json"))
    assert json.loads(capsys.readouterr().out)["processes"] is None


def test_ps_output_is_none_on_a_nonzero_exit(monkeypatch):
    class R:
        returncode, stdout = 1, ""
    monkeypatch.setattr(sw.subprocess, "run", lambda *a, **k: R())
    assert sw._ps_output() is None


def test_closeout_names_a_missing_lessons_learned_file_as_info_only(tmp_path, monkeypatch, capsys):
    """2171.F4 (org ruling): the jsonl row is required; rule 18's /lessons-learned .md file is
    shown as INFO and never fails the run."""
    rc, out, run = _co(tmp_path, monkeypatch, capsys)
    les = tmp_path / "output" / "lessons-1201"
    assert rc == 0 and "closeout: OK" in out
    assert f"closeout: INFO job-search-aa-111111 has no /lessons-learned file {les / 'job-search-aa-111111.md'}" in out
    (les / "job-search-aa-111111.md").write_text("# lessons\n", encoding="utf-8")
    rc, out, _ = _co(tmp_path, monkeypatch, capsys, fresh=False)
    assert rc == 0 and "INFO" not in out


@pytest.mark.parametrize("name", ["Org-State.md", "ORG-STATE.MD", "org-state.md"])
def test_write_state_refuses_org_state_md_in_any_case(tmp_path, capsys, name):
    """2171.F9: APFS is case-insensitive, so Org-State.md is org-state.md."""
    d = _done_ws(tmp_path)
    with pytest.raises(SystemExit) as e:
        sw.main(_args(tmp_path, d, "--write-state", str(tmp_path / name)))
    assert e.value.code == 2


def test_heartbeat_is_written_even_when_the_watch_then_crashes(tmp_path, monkeypatch):
    """2171.F10: the heartbeat goes before the watch; a crash in the watch still leaves it."""
    def boom(*a, **k):
        raise RuntimeError("watch crashed")
    monkeypatch.setattr(sw, "latest_headings", boom)
    hb = tmp_path / "hb.txt"
    with pytest.raises(RuntimeError):
        sw.main(_hb_args(tmp_path, "--heartbeat", str(hb), "--org-id", "ORG t"))
    assert HB_RE.match(hb.read_text(encoding="utf-8"))


# --- U11 (swarm L7c): P0-only round 2 fixes 2.F1, 2.F2 ------------------------------------------

@pytest.mark.parametrize("name", ["org-state.md", "Org-State.md"])
def test_heartbeat_refuses_org_state_md(tmp_path, name):
    """2.F1: a heartbeat path named org-state.md would replace the org's notes each tick."""
    notes = tmp_path / name
    notes.write_text("the org's notes\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        sw.main(_hb_args(tmp_path, "--heartbeat", str(notes), "--org-id", "ORG t"))
    assert e.value.code == 2
    assert notes.read_text(encoding="utf-8") == "the org's notes\n"


@pytest.mark.parametrize("cmd,kind", [
    ("python3 -X utf8 tools/mutation_check.py tools/x.py", "mutation_check"),
    ("python3 -I tools/suite_record.py run", "suite_record"),
    ("python3 -W ignore tools/codex_verify.py --model fable", "codex_verify"),
    ("python3 -Wignore -u tools/codex_verify.py", "codex_verify"),
    ("python3 -m tools.mutation_check tools/x.py", "mutation_check"),
    ("python3 -m mutation_check tools/x.py", "mutation_check"),
    ("python3 -mtools.mutation_check tools/x.py", "mutation_check"),   # attached -m (R8)
    ("python3 -I -msuite_record run", "suite_record"),
    ("/usr/bin/env python3 tools/suite_record.py run", "suite_record"),
    ("/usr/bin/env PYTHONIOENCODING=utf-8 python3 -X utf8 tools/mutation_check.py x", "mutation_check"),
    ("timeout 600 python3 -X utf8 tools/codex_verify.py", "codex_verify"),
])
def test_heavy_processes_sees_interpreter_options_module_and_env_forms(cmd, kind):
    """2.F2: these forms ran unseen, so --closeout could say OK with the job running."""
    (row,) = sw.heavy_processes(f"  501 01:00 {cmd}\n")
    assert row["kind"] == kind and row["pid"] == 501


@pytest.mark.parametrize("cmd", [
    "python3 -c import mutation_check",
    "python3 -m pytest tests/scripts/test_mutation_check.py",
    "python3 -mpytest tests/scripts/test_mutation_check.py",
    "python3 -X utf8 tools/other.py mutation_check.py",
    "grep -n codex_verify.py tools/",
])
def test_heavy_processes_still_ignores_mentions(cmd):
    assert sw.heavy_processes(f"  502 00:10 {cmd}\n") == []


# --- U12 (swarm L7c): tests for the survivors of the mutation run at the U11 tip ----------------

def test_ps_output_returns_the_text_on_success(monkeypatch):
    class R:
        returncode, stdout = 0, "  1 00:01 init\n"
    monkeypatch.setattr(sw.subprocess, "run", lambda *a, **k: R())
    assert sw._ps_output() == "  1 00:01 init\n"


def test_heavy_processes_skips_short_and_non_pid_lines():
    ps = ("\n   \n12 00:01\nabc 00:01 python3 tools/mutation_check.py x\n"
          "501 01:00 python3 tools/mutation_check.py x\n")
    assert [r["pid"] for r in sw.heavy_processes(ps)] == [501]


@pytest.mark.parametrize("cmd", [
    "timeout -k 5 600 python3 tools/codex_verify.py --model fable",
    "timeout -s KILL 600 python3 tools/codex_verify.py",
    "timeout --foreground 600 python3 tools/codex_verify.py",
])
def test_heavy_processes_reads_timeout_options(cmd):
    (row,) = sw.heavy_processes(f"  601 00:05 {cmd}\n")
    assert row["kind"] == "codex_verify" and row["args"].startswith("tools/codex_verify.py")


@pytest.mark.parametrize("cmd", [
    "python3 -c tools/mutation_check.py",       # -c runs a string, not that file (3.F2)
    "python3 -X utf8",                           # nothing after the options
    "python3",
])
def test_heavy_processes_ignores_c_strings_and_bare_interpreters(cmd):
    assert sw.heavy_processes(f"  602 00:05 {cmd}\n") == []


def test_closeout_skips_a_bad_json_line_without_counting_it(tmp_path):
    les = tmp_path / "lessons.jsonl"
    les.write_text("not json\n" + json.dumps({"session": "proj-a1-abc123"}) + "\n{broken\n", encoding="utf-8")
    co = sw.closeout(tmp_path, les, ["proj-a1-abc123"], "")
    assert co["sessions"][0]["lessons"] == 1


def test_failed_heartbeat_write_leaves_no_tmp_file(tmp_path, monkeypatch):
    def fail(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(sw.os, "replace", fail)
    p = tmp_path / "org-heartbeat.txt"
    assert sw.write_heartbeat([p], "ORG t") == [str(p)]
    assert list(tmp_path.iterdir()) == []


def test_failed_state_write_leaves_no_tmp_file(tmp_path, monkeypatch):
    def fail(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(sw.os, "replace", fail)
    assert sw.write_state(tmp_path / "org-watch.md", ["line"]) is not None
    assert list(tmp_path.iterdir()) == []


def test_processes_says_none_only_when_there_are_none(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sw, "_ps_output", lambda: "  1 00:01 /sbin/launchd\n")
    sw.main(_hb_args(tmp_path, "--processes"))
    assert "proc: none of codex_verify" in capsys.readouterr().out
    monkeypatch.setattr(sw, "_ps_output", lambda: "  9 00:01 python3 tools/codex_verify.py --bar\n")
    sw.main(_hb_args(tmp_path, "--processes"))
    assert "proc: none of" not in capsys.readouterr().out


def test_clean_closeout_prints_no_processes_or_lock_line(tmp_path, monkeypatch, capsys):
    rc, out, _ = _co(tmp_path, monkeypatch, capsys)
    assert rc == 0 and "closeout: OK" in out
    assert "closeout: processes left" not in out and "closeout: suite lock" not in out


# --- swarm-watch-1211b: the parked swarm-watch-r3-1129 fixes on current main (Q-I a) ---

def test_a_non_utf8_workstream_file_is_skipped_not_fatal(tmp_path):
    d = _ws(tmp_path, [_heading("2026-11-28 12:30", "S1: readable")])
    (d / "binary.md").write_bytes(b"\xff\xfe## not text\n")
    latest = sw.latest_headings(sorted(d.glob("*.md")), ["S1"], datetime(2026, 11, 28))
    assert latest["S1"].title == "S1: readable"


@pytest.mark.parametrize("make", [
    lambda p: p.write_text("not a directory\n", encoding="utf-8"),  # a file
    lambda p: None,                                                 # missing
])
def test_cli_workstreams_that_is_not_a_directory_is_a_usage_error(tmp_path, make):
    brief = tmp_path / "brief.md"
    brief.write_text(BRIEF, encoding="utf-8")
    ws = tmp_path / "ws"
    make(ws)
    r = _run("--brief", str(brief), "--workstreams", str(ws), "--no-suite", "--json",
             "--since", "2026-11-28 12:00")
    assert r.returncode == 2, r.stdout
    assert "--workstreams is not a directory" in r.stderr


def test_cli_non_utf8_brief_is_a_usage_error(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_bytes(b"\xff\xfe## Sections\n")
    d = _ws(tmp_path, [])
    r = _run("--brief", str(brief), "--workstreams", str(d), "--no-suite", "--since", "2026-11-28 12:00")
    assert r.returncode == 2
    assert "cannot read brief" in r.stderr


# --- the runs that go, read from their locks (design DP-122726-S1-1, 2026-12-27) ---------------
# Each expected run is a lock the test itself holds, never a grant and never a process name.

@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with one commit and its own lock store: (folder, commit id)."""
    monkeypatch.setattr(sw.mc, "backup_dir", lambda: tmp_path / "locks")
    (tmp_path / "locks").mkdir()
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
         "--allow-empty", "-m", "first")
    return root, _git(root, "rev-parse", "HEAD")


def _git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def hold():
    """hold(folder, text): take the mutation lock of that folder, as a run does."""
    taken = []

    def take(folder, text="pid=41 since=2026-12-27T20:08:34"):
        f = open(sw.mc._run_lock_path(Path(folder).resolve()), "w", encoding="utf-8")
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write(text)
        f.flush()
        taken.append(f)
    yield take
    for f in taken:
        f.close()


def test_every_held_mutation_lock_is_a_run(repo, hold, tmp_path):
    root, sha = repo
    _git(root, "worktree", "add", "-q", "-b", "part/one", str(tmp_path / "one"))
    _git(root, "worktree", "add", "-q", "--detach", str(tmp_path / "copy"))
    _git(root, "worktree", "add", "-q", "-b", "quiet", str(tmp_path / "quiet"))
    hold(root)
    hold(tmp_path / "one", "pid=42 since=2026-12-27T21:00:00")
    hold(tmp_path / "copy", "")
    got = sw.mutation_runs(root)
    said = "lock file says pid 41 since 2026-12-27T20:08:34"
    assert got["asked"] == 4 and got["unread"] == []
    assert sw.mutation_lines(got) == [
        f"mutation: going in {root.resolve()} (main), {said}",
        f"mutation: going in {(tmp_path / 'copy').resolve()} (detached at {sha[:8]}), "
        "lock file says nothing readable",
        f"mutation: going in {(tmp_path / 'one').resolve()} (part/one), "
        "lock file says pid 42 since 2026-12-27T21:00:00"]


def test_expected_runs_come_from_locks_the_test_holds(repo, hold):
    """The lock file of a run that has ended still holds its text; only the lock counts."""
    root, _ = repo
    lock = sw.mc._run_lock_path(root.resolve())
    lock.write_text("pid=41 since=2026-12-27T20:08:34", encoding="utf-8")
    assert sw.mutation_lines(sw.mutation_runs(root)) == ["mutation: none going in 1 folder, 0 not read"]
    hold(root)
    assert len(sw.mutation_runs(root)["runs"]) == 1


def test_a_lock_that_cannot_be_read_is_named_and_not_counted(repo, hold, tmp_path):
    root, _ = repo
    _git(root, "worktree", "add", "-q", "-b", "one", str(tmp_path / "one"))
    lock = sw.mc._run_lock_path((tmp_path / "one").resolve())
    lock.mkdir()                                    # cannot be opened as a file
    assert sw.mutation_lines(sw.mutation_runs(root)) == [
        f"mutation: NOT READ: {lock}: Is a directory",
        "mutation: none going in 1 folder, 1 not read"]
    hold(root)
    lines = sw.mutation_lines(sw.mutation_runs(root))
    assert len(lines) == 2 and lines[0].startswith("mutation: going in ")
    assert lines[1] == f"mutation: NOT READ: {lock}: Is a directory"


def test_the_folders_come_from_the_root_and_not_from_git_variables(repo, hold, tmp_path, monkeypatch):
    """A git hook sets GIT_DIR; the list then has to stay that of the asked repository."""
    root, _ = repo
    hold(root)
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    assert [r["folder"] for r in sw.mutation_runs(root)["runs"]] == [str(root.resolve())]


def test_a_failing_worktree_list_is_not_read_and_never_none(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    (line,) = sw.mutation_lines(sw.mutation_runs(tmp_path))
    assert line.startswith("mutation: NOT READ: git worktree list: fatal: not a git repository")


@pytest.mark.parametrize("state,detail,lines", [
    ("free", {"status": "free", "held": []}, ["suite: none recorded (a sweep holds no lock; --processes lists it)"]),
    ("held", {"held": []}, ["suite: going, has not named itself yet"]),
    ("held", {}, ["suite: going, has not named itself yet"]),
    ("held", {"held": [{"branch": "part/one", "started_at": "2026-12-28T04:11:16+00:00", "pid": 7},
                       {"branch": "a3bfb9004c43", "started_at": None, "pid": None}]},
     ["suite: going for part/one, record says pid 7 since 2026-12-28T04:11:16+00:00",
      "suite: going for a3bfb9004c43, record says pid None since None"]),
    ("lock not found", {"message": "no lock"}, ['suite: NOT READ: lock not found {"message": "no lock"}']),
    ("error", {"raw": ""}, ['suite: NOT READ: error {"raw": ""}'])])
def test_a_suite_is_printed_as_its_record_names_it(state, detail, lines):
    assert sw.suite_lines({"rc": 9, "state": state, "detail": detail}) == lines


def test_no_line_speaks_of_slots_windows_or_memory(repo, hold, tmp_path, monkeypatch, capsys):
    root, _ = repo
    hold(root)
    monkeypatch.setattr(sw, "main_checkout", lambda: root)
    monkeypatch.setattr(sw, "suite_status", lambda r: {"rc": 0, "state": "free", "detail": {"held": []}})
    args = [x for x in _hb_args(tmp_path) if x != "--no-suite"]
    sw.main([*args, "--all"])
    out = capsys.readouterr().out
    assert "suite: none recorded (a sweep holds no lock; --processes lists it)" in out and f"mutation: going in {root.resolve()} (main)" in out
    assert not re.search(r"\b(slot|grant|free|unused|idle|release|window|memory)\b", out)
    sw.main([*args, "--json"])
    assert [r["branch"] for r in json.loads(capsys.readouterr().out)["mutation"]["runs"]] == ["main"]
