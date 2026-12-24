"""tools/swarm_watch.py: the organizer check at login, the park record, and the silent clean tick
(swarm 122326 S7; orchestration.md:2643, :2473, :2123).

  * a swarm whose organizer stopped is reported with the command that reopens it; a fresh
    heartbeat, an ended swarm and a closed swarm print nothing. A heartbeat written before the
    last boot is stale at any age: on 2026-12-23 the Mac restarted 8 minutes after the
    organizer's last write, so its age alone would have said nothing;
  * a parked section is not STALE until it is relaunched, and one with no launch row is not live;
  * a clean tick prints nothing, and the generated state file still holds the table.
"""
import json
import plistlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import launch_swarm  # noqa: E402
import swarm_events as se  # noqa: E402
import swarm_watch as sw  # noqa: E402
import workstream_write as ww  # noqa: E402

BRIEF = "# Run\n\n## Sections\n### S1: first | moves: speed\n### S2: second | moves: speed\n"
NOW = datetime(2026, 12, 23, 8, 0)          # a login just after the restart
BOOT = datetime(2026, 12, 23, 7, 58)
FUTURE, PAST = "2026-12-24T16:00-08:00", "2026-12-22T16:00-08:00"


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


def _launch(root, section="S1", at=NOW - timedelta(hours=12), stem="122226", ends_at=FUTURE, **over):
    row = {"kind": "launch", "source": "launch", "at": _utc(at), "stem": stem, "section": section,
           "session": f"id-{section}", "opened": True, "branch": "b",
           "brief_path": f"output/swarm-{stem}/prompts/brief-x.md", **over}
    if ends_at:
        row["ends_at"] = ends_at
    p = root / se.EVENTS
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _run_dir(root, stem="122226", beat=None, successor=True):
    run = root / "output" / f"swarm-{stem}"
    (run / "prompts").mkdir(parents=True, exist_ok=True)
    (run / "brief.md").write_text(BRIEF, encoding="utf-8")
    if beat is not None:
        text = beat if isinstance(beat, str) else f"{beat:%Y-%m-%d %H:%M:%S} PST Swarm swarm-{stem}\n"
        (run / "org-heartbeat.txt").write_text(text, encoding="utf-8")
    if successor:
        (run / "prompts" / "ORG-successor-current.txt").write_text("take over\n", encoding="utf-8")
    return run


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / "data" / "workstreams").mkdir(parents=True)
    monkeypatch.setattr(sw, "main_checkout", lambda: tmp_path)
    monkeypatch.setattr(sw, "last_boot", lambda: BOOT)
    return tmp_path


def _check(*extra):
    return sw.main(["--org-check", "--now", f"{NOW:%Y-%m-%d %H:%M}", *extra])


# ---------------------------------------------------------------- the organizer check

@pytest.mark.parametrize("beat, ends_at, reported", [
    (NOW - timedelta(minutes=10), FUTURE, "before the restart"),  # the 2026-12-23 case
    (None, FUTURE, "no heartbeat"),
    ("13:55 PST | org -58 | ended for reboot\n", FUTURE, "cannot be read"),
    (NOW - timedelta(minutes=61), "tomorrow", "recorded end cannot be read"),
    (NOW - timedelta(minutes=1), FUTURE, None),                   # written after the boot: fresh
    (NOW - timedelta(minutes=61), PAST, None),                    # the swarm has ended
    (NOW - timedelta(minutes=61), None, None),                    # no recorded end
], ids=["before-boot", "missing", "unreadable", "unreadable-end", "fresh", "ended", "no-end"])
def test_login_check_reports_a_stale_heartbeat(root, capsys, beat, ends_at, reported):
    run = _run_dir(root, beat=beat)
    _launch(root, ends_at=ends_at)
    rc = _check()
    out = capsys.readouterr().out
    if reported is None:
        assert (rc, out) == (0, "")
    else:
        assert rc == 1
        assert "swarm-122226" in out and reported in out and f"bash {run / 'reopen-org.sh'}" in out


@pytest.mark.parametrize("boot", [None, NOW - timedelta(days=3)], ids=["boot-unknown", "boot-long-ago"])
@pytest.mark.parametrize("minutes, stale", [(59, False), (60, True)])
def test_the_age_limit_holds_with_no_restart_in_between(root, monkeypatch, capsys, minutes, stale, boot):
    monkeypatch.setattr(sw, "last_boot", lambda: boot)
    _run_dir(root, beat=NOW - timedelta(minutes=minutes))
    _launch(root)
    assert _check() == (1 if stale else 0)
    said = capsys.readouterr()
    assert ("judged by age alone" in said.err) == (boot is None)
    assert ("60 min ago" in said.out) == stale


def test_a_closed_swarm_is_not_reported_before_its_recorded_end(root, capsys):
    run = _run_dir(root, beat=NOW - timedelta(hours=3))
    _launch(root)
    (run / "RETRO.md").write_text("# Retro\n", encoding="utf-8")
    assert (_check(), capsys.readouterr().out) == (0, "")


@pytest.mark.parametrize("closed", [False, True])
def test_a_run_folder_with_no_date_in_its_name_is_checked_too(root, capsys, closed):
    """launch_swarm records the folder's name as the stem when it holds no date."""
    run = _run_dir(root, stem="122226", beat=NOW - timedelta(hours=3))
    run = run.rename(root / "output" / "trial-run")
    _launch(root, stem="trial-run", brief_path="output/trial-run/prompts/brief-x.md")
    if closed:
        (run / "RETRO.md").write_text("# Retro\n", encoding="utf-8")
    assert _check() == (0 if closed else 1)
    assert ("trial-run: the organizer has stopped" in capsys.readouterr().out) == (not closed)


def test_the_newest_recorded_end_counts_as_swarm_events_reads_it(root, monkeypatch):
    """Parity with swarm_events.ended, whose rule this is: the newest ends_at wins, and a later
    row with none changes nothing."""
    monkeypatch.setattr(se, "main_checkout", lambda p: root)
    _run_dir(root, beat=NOW - timedelta(hours=3))
    for ends, want in ((PAST, 0), (FUTURE, 1), (None, 1), (PAST, 0)):
        _launch(root, ends_at=ends)
        assert _check() == want
        theirs = se.ended(root, None, now=NOW.astimezone(), session="id-S1")
        assert (theirs is None) == (want == 1)


@pytest.mark.parametrize("brief_path", ["/private/var/folders/x/pytest-1/swarm-010126/brief.md",
                                        "output/brief.md", "../elsewhere/swarm-010126/brief.md"])
def test_a_launch_row_from_outside_the_runs_folder_is_skipped(root, capsys, brief_path):
    _launch(root, stem="010126", ends_at="2099-01-01T06:00-08:00", brief_path=brief_path)
    assert (_check(), capsys.readouterr().out) == (0, "")


def test_no_events_file_prints_nothing(root, capsys):
    assert (_check(), capsys.readouterr().out) == (0, "")


def test_brief_narrows_the_check_to_one_swarm(root, capsys):
    for stem in ("122226", "122326"):
        _run_dir(root, stem=stem, beat=NOW - timedelta(hours=3))
        _launch(root, stem=stem)
    assert _check("--brief", str(root / "output" / "swarm-122326" / "brief.md")) == 1
    out = capsys.readouterr().out
    assert "swarm-122326" in out and "swarm-122226" not in out


@pytest.mark.parametrize("args, said", [
    (["--org-check", "--brief", "notes/brief.md"], "--brief is not in a swarm folder: notes/brief.md"),
    (["--since", "2026-12-22 18:00"], "--brief is required (only --org-check runs without it)"),
], ids=["brief-outside-a-run-folder", "tick-without-a-brief"])
def test_a_wrong_or_missing_brief_is_a_usage_error(root, capsys, args, said):
    """A stale swarm exists, so a check that ignored the wrong --brief would report it."""
    _run_dir(root, beat=NOW - timedelta(hours=3))
    _launch(root)
    with pytest.raises(SystemExit) as e:
        sw.main([*args, "--now", f"{NOW:%Y-%m-%d %H:%M}"])
    got = capsys.readouterr()
    assert e.value.code == 2 and said in got.err and got.out == ""


def test_the_reopen_script_holds_the_launchers_window_command(root):
    run = _run_dir(root, beat=NOW - timedelta(hours=3))
    _launch(root)
    (run / "reopen-org.sh").write_text("an older script\n", encoding="utf-8")
    _check()
    script = (run / "reopen-org.sh").read_text(encoding="utf-8")
    want = launch_swarm.window_command(root, run / "prompts" / "ORG-successor-current.txt",
                                       name="org-122226-0800")
    assert script.splitlines() == ["#!/bin/bash", want]
    assert subprocess.run(["bash", "-n", str(run / "reopen-org.sh")]).returncode == 0


def test_with_no_successor_prompt_the_report_says_so_and_writes_no_script(root, capsys):
    run = _run_dir(root, beat=NOW - timedelta(hours=3), successor=False)
    _launch(root)
    assert _check() == 1
    out = capsys.readouterr().out
    assert "ORG-successor-current.txt is missing" in out and str(run / "brief.md") in out
    assert not (run / "reopen-org.sh").exists()


@pytest.mark.parametrize("sent, rc", [(True, 0), (False, 1)])
def test_notify_sends_the_command_and_opens_no_session(root, monkeypatch, capsys, sent, rc):
    """Exit 0 once Nick was told (a launchd job that did its work), 1 when he was not."""
    calls = []

    def fake(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0 if sent else 1, "", "")
    monkeypatch.setattr(sw.subprocess, "run", fake)
    monkeypatch.setattr(launch_swarm, "open_window", lambda cmd: pytest.fail("a session was started"))
    run = _run_dir(root, beat=NOW - timedelta(hours=3))
    _launch(root)
    assert _check("--notify") == rc
    assert capsys.readouterr().err == ("" if sent else "notification not sent for swarm-122226\n")
    (argv,) = calls
    assert argv[0] == "osascript" and "display notification" in " ".join(argv)
    assert f"bash {run / 'reopen-org.sh'}" in argv[-1]


@pytest.mark.parametrize("error", [OSError("no osascript"), subprocess.TimeoutExpired("osascript", 30)],
                         ids=["cannot-start", "timeout"])
def test_notify_is_false_when_osascript_does_not_finish(root, monkeypatch, capsys, error):
    def fake(*a, **k):
        raise error
    monkeypatch.setattr(sw.subprocess, "run", fake)
    assert sw.notify("title", "body") is False
    _run_dir(root, beat=NOW - timedelta(hours=3))
    _launch(root)
    assert _check("--notify") == 1
    got = capsys.readouterr()
    assert "swarm-122226: the organizer has stopped" in got.out
    assert got.err == "notification not sent for swarm-122226\n"


def test_notify_with_nothing_stale_sends_nothing(root, monkeypatch):
    monkeypatch.setattr(sw.subprocess, "run", lambda *a, **k: pytest.fail("notified"))
    _run_dir(root, beat=NOW - timedelta(minutes=1))
    _launch(root)
    assert _check("--notify") == 0


@pytest.mark.parametrize("out, rc, want", [
    ("{ sec = 1798041488, usec = 991882 } Wed Dec 23 07:58:08 2026\n", 0, 1798041488),
    ("", 0, None), ("{ sec = 1798041488, usec = 1 }", 1, None)])
def test_last_boot_reads_sysctl(monkeypatch, out, rc, want):
    monkeypatch.setattr(sw.subprocess, "run",
                        lambda argv, **k: subprocess.CompletedProcess(argv, rc, out, ""))
    assert sw.last_boot() == (datetime.fromtimestamp(want) if want else None)


def test_the_heartbeat_reader_reads_what_the_writer_writes(tmp_path):
    p = tmp_path / "org-heartbeat.txt"
    assert sw.write_heartbeat([p], "Swarm swarm-122326") == []
    assert abs((datetime.now() - sw.read_heartbeat(p)).total_seconds()) < 120


def test_the_login_plist_runs_the_check_at_load_and_is_not_a_default_job():
    p = REPO_ROOT / "tools" / "launchd" / "com.nickmagnuson.jobsearch.swarm-login.plist"
    raw = p.read_bytes()
    d = plistlib.loads(raw)
    assert d["RunAtLoad"] is True and "StartInterval" not in d and "StartCalendarInterval" not in d
    assert d["ProgramArguments"][-1].endswith('tools/swarm_watch.py" --org-check --notify')
    assert b"install: default" not in raw


# ---------------------------------------------------------------- parked and never launched

def _tick(root, *extra, now="2026-12-23 08:00"):
    return sw.main(["--brief", str(root / "output" / "swarm-122226" / "brief.md"),
                    "--since", "2026-12-22 18:00", "--now", now, "--no-suite", *extra])


def _log(root, *headings):
    (root / "data" / "workstreams" / "orchestration.md").write_text(
        "\n".join(ww.HEADING_FMT.format(stamp=s, title=t) for s, t in headings) + "\n", encoding="utf-8")


def _park(root, section="S2", reason="waits for the owner"):
    f = root / "reason.txt"
    f.write_text(reason, encoding="utf-8")
    return sw.main(["--brief", str(root / "output" / "swarm-122226" / "brief.md"),
                    "--park", section, "--reason-file", str(f)])


@pytest.mark.parametrize("park, relaunch, rc, flag", [
    (False, None, 1, "STALE"),                 # the writer guard: no record, still an alarm
    (True, None, 0, "parked"),
    (True, timedelta(minutes=5), 1, "STALE"),  # relaunched after the park, then silent 2 h
], ids=["not-parked", "parked", "relaunched"])
def test_a_parked_section_is_not_stale_until_it_is_relaunched(root, capsys, park, relaunch, rc, flag):
    _run_dir(root)
    _launch(root, "S1")
    _launch(root, "S2")
    parked_at = datetime.now()
    later = f"{parked_at + timedelta(hours=2, minutes=5):%Y-%m-%d %H:%M}"
    _log(root, (later, "S1: fresh"), ("2026-12-22 21:00", "S2: last entry"))
    if park:
        assert _park(root) == 0
    if relaunch:
        _launch(root, "S2", at=parked_at + relaunch)
    capsys.readouterr()
    assert _tick(root, "--json", now=later) == rc
    rows = {r["label"]: r for r in json.loads(capsys.readouterr().out)["labels"]}
    assert rows["S2"]["flag"] == flag
    assert rows["S2"].get("parked") == ("waits for the owner" if flag == "parked" else None)


def test_parking_says_what_was_parked_and_until_when(root, capsys):
    _run_dir(root)
    assert _park(root, reason="waits for\n the owner") == 0
    assert capsys.readouterr().out == "parked S2 until its next launch: waits for the owner\n"


def test_no_park_file_parks_nothing(tmp_path):
    assert sw.parked_sections(tmp_path, {}) == {}


@pytest.mark.parametrize("bad", ["not json", "[]", '{"section": "S1"}'],
                         ids=["not-json", "not-an-object", "keys-missing"])
def test_a_park_line_that_does_not_parse_parks_nothing_and_hides_no_other(tmp_path, bad):
    good = json.dumps({"section": "S2", "at": "2026-12-23T07:00:00-08:00", "reason": "waits"})
    path = tmp_path / sw.PARKED
    path.write_text(f"{bad}\n", encoding="utf-8")
    assert sw.parked_sections(tmp_path, {}) == {}
    path.write_text(f"{bad}\n{good}\n{bad}\n", encoding="utf-8")
    assert sw.parked_sections(tmp_path, {}) == {"S2": "waits"}


def test_the_state_file_shows_the_park_reason(root):
    run = _run_dir(root)
    _launch(root, "S2")
    _park(root)
    _tick(root, "--write-state", str(run / "org-watch.md"))
    line = [l for l in (run / "org-watch.md").read_text(encoding="utf-8").splitlines() if l.startswith("S2")]
    assert "parked" in line[0] and "waits for the owner" in line[0]


@pytest.mark.parametrize("args", [["--park", "S9"], ["--park", "S2", "blank"], ["--park", "S2", "none"]])
def test_a_park_needs_a_section_of_the_brief_and_a_reason(root, args):
    run = _run_dir(root)
    f = root / "r.txt"
    f.write_text(" \n" if "blank" in args else "a reason", encoding="utf-8")
    reason = [] if "none" in args else ["--reason-file", str(f)]
    with pytest.raises(SystemExit) as e:
        sw.main(["--brief", str(run / "brief.md"), *args[:2], *reason])
    assert e.value.code == 2 and not (run / "parked.jsonl").exists()


def test_a_reason_file_that_cannot_be_read_is_a_usage_error(root, capsys):
    run = _run_dir(root)
    with pytest.raises(SystemExit) as e:
        sw.main(["--brief", str(run / "brief.md"), "--park", "S2", "--reason-file", str(root / "none.txt")])
    assert e.value.code == 2 and "cannot read --reason-file:" in capsys.readouterr().err
    assert not (run / "parked.jsonl").exists()


@pytest.mark.parametrize("s2_row, extra, flag", [
    (None, [], "idle-none"),                                   # never launched
    ({"opened": False}, [], "idle-none"),                      # its window did not open
    ({"at": NOW - timedelta(minutes=5)}, [], "ok"),            # opened 5 minutes ago, no entry yet
    ({"at": NOW - timedelta(minutes=30)}, [], "STALE"),        # opened 30 minutes ago, still no entry
    (None, ["--live", "S1", "S2"], "STALE"),                   # the org named it live
], ids=["no-row", "not-opened", "just-opened", "opened-and-silent", "named-live"])
def test_a_section_counts_as_live_from_its_launch(root, capsys, s2_row, extra, flag):
    _run_dir(root)
    _log(root, ("2026-12-23 07:55", "S1: fresh"))
    _launch(root, "S1")
    if s2_row is not None:
        _launch(root, "S2", **s2_row)
    rc = _tick(root, "--json", *extra)
    rows = {r["label"]: r["flag"] for r in json.loads(capsys.readouterr().out)["labels"]}
    assert rows == {"S1": "ok", "S2": flag} and rc == (1 if flag == "STALE" else 0)


def test_with_no_launch_row_for_the_swarm_every_section_is_live(root):
    _run_dir(root)
    _launch(root, stem="122126")
    assert _tick(root, "--json") == 1


# ---------------------------------------------------------------- the clean tick

@pytest.mark.parametrize("stamp, extra, rc, table", [
    ("2026-12-23 07:55", [], 0, False),
    ("2026-12-23 07:55", ["--all"], 0, True),    # asked for
    ("2026-12-23 07:00", [], 1, True),
    ("2026-12-23 07:55", ["--heartbeat", "/no-such-dir/hb.txt", "--org-id", "x"], 2, True),
], ids=["clean", "clean-all", "stale", "heartbeat-not-written"])
def test_a_clean_tick_prints_nothing(root, capsys, stamp, extra, rc, table):
    run = _run_dir(root)
    _launch(root, "S1")
    _log(root, (stamp, "S1: entry"))
    state = run / "org-watch.md"
    assert _tick(root, "--write-state", str(state), *extra) == rc
    out = capsys.readouterr().out
    assert ("S1: entry" in out) if table else out == ""
    assert "S1: entry" in state.read_text(encoding="utf-8")
