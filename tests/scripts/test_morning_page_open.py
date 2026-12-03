"""Tests for tools/morning_page_open.py, the job that puts the morning page on the laptop
screen (dash-1202, unit 1).

No test opens a window. The window list, the screen list and the opener are passed in as
stubs, and every subprocess of the real script runs with osascript and open replaced on PATH
by stubs (_stub_bin). Two tests do run the system osascript on purpose, gated on its
presence, against a browser name that does not exist; nothing there can open a window.
"""
import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))
import morning_page_open as mpo  # noqa: E402

PLIST = TOOLS / "launchd" / "com.nickmagnuson.jobsearch.morning-page-open.plist"
PAGE = "file:///repo/output/morning-page/index.html"
NINE = datetime(2026, 1, 7, 9, 0)


# --- the open-or-skip decision ----------------------------------------------------------

def test_no_window_shows_the_page_so_it_opens():
    assert mpo.decide(["https://example.com/"], PAGE, opened_before=False, now=NINE) == "open"


def test_a_window_showing_the_page_is_found_open_and_not_opened_again():
    assert mpo.decide(["https://example.com/", PAGE], PAGE, False, NINE) == "found_open"


def test_the_page_after_a_meta_refresh_or_with_a_fragment_still_counts_as_open():
    assert mpo.decide([PAGE + "#drift"], PAGE, False, NINE) == "found_open"
    assert mpo.decide([PAGE + "?r=1"], PAGE, False, NINE) == "found_open"


def test_a_different_file_in_the_same_folder_is_not_the_page():
    other = "file:///repo/output/morning-page/2026-01-06.html"
    assert mpo.decide([other], PAGE, False, NINE) == "open"


def test_no_browser_running_means_an_empty_list_and_an_open():
    assert mpo.decide([], PAGE, False, NINE) == "open"


def test_a_failed_window_query_never_opens_a_second_copy():
    # None = osascript failed (permission not granted, browser hung). Opening blind would
    # stack a new window every 15 minutes.
    assert mpo.decide(None, PAGE, False, NINE) == "query_failed"


def test_closed_after_an_open_today_is_left_closed():
    assert mpo.REOPEN_AFTER_CLOSE is False
    assert mpo.decide([], PAGE, opened_before=True, now=NINE) == "closed_by_user"


def test_reopen_after_close_is_one_constant(monkeypatch):
    monkeypatch.setattr(mpo, "REOPEN_AFTER_CLOSE", True)
    assert mpo.decide([], PAGE, opened_before=True, now=NINE) == "open"


@pytest.mark.parametrize("hm,inside", [((6, 59), False), ((7, 0), True), ((18, 59), True),
                                       ((19, 0), True), ((19, 1), False), ((23, 0), False)])
def test_hours_are_0700_to_1900(hm, inside):
    now = datetime(2026, 1, 7, *hm)
    got = mpo.decide([], PAGE, False, now)
    assert (got == "open") is inside
    if not inside:
        assert got == "outside_hours"


# --- the laptop display ------------------------------------------------------------------

SCREENS = [
    {"builtin": False, "x": 0, "y": 93, "w": 1920, "h": 957, "mainH": 1080},
    {"builtin": True, "x": -1512, "y": 98, "w": 1512, "h": 950, "mainH": 1080},
    {"builtin": False, "x": 1920, "y": 0, "w": 1920, "h": 1080, "mainH": 1080},
]


def test_bounds_are_the_built_in_screen_in_top_left_coordinates():
    # AppKit frames have a bottom-left origin; AppleScript bounds are top-left from the
    # main screen. top = mainH - (y + h) = 1080 - 1048 = 32.
    assert mpo.laptop_bounds(SCREENS) == [-1512, 32, 0, 982]


def test_no_built_in_screen_gives_no_bounds():
    assert mpo.laptop_bounds([s for s in SCREENS if not s["builtin"]]) is None
    assert mpo.laptop_bounds(None) is None


# --- the log and opened_today --------------------------------------------------------------

def test_every_action_is_logged_with_the_writer_shape(tmp_path):
    log = tmp_path / "open-log.jsonl"
    mpo.record(log, "opened", NINE)
    mpo.record(log, "found_open", datetime(2026, 1, 7, 9, 15))
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert [r["action"] for r in rows] == ["opened", "found_open"]
    assert all(r["writer"] == mpo.WRITER and r["v"] == mpo.SCHEMA_V for r in rows)
    assert rows[0]["ts"].startswith("2026-01-07T09:00")


def test_opened_today_reports_the_first_open_or_found_open(tmp_path):
    log = tmp_path / "open-log.jsonl"
    mpo.record(log, "outside_hours", datetime(2026, 1, 7, 6, 0))
    mpo.record(log, "found_open", datetime(2026, 1, 7, 7, 0))
    mpo.record(log, "opened", datetime(2026, 1, 7, 9, 30))
    mpo.record(log, "opened", datetime(2026, 1, 6, 8, 0))
    assert mpo.opened_today(log, date(2026, 1, 7)) == {"opened": True, "first": "07:00"}
    assert mpo.opened_today(log, date(2026, 1, 8)) == {"opened": False, "first": None}


def test_opened_today_ignores_lines_not_in_the_writer_shape(tmp_path):
    log = tmp_path / "open-log.jsonl"
    bad = [
        "not json",
        json.dumps({"ts": "2026-01-07T08:00:00", "action": "opened"}),  # no writer
        json.dumps({"v": 1, "writer": "someone_else", "ts": "2026-01-07T08:00:00",
                    "action": "opened"}),
        json.dumps({"v": 2, "writer": mpo.WRITER, "ts": "2026-01-07T08:00:00",
                    "action": "opened"}),
        json.dumps({"v": 1, "writer": mpo.WRITER, "ts": "garbage", "action": "opened"}),
        json.dumps({"v": 1, "writer": mpo.WRITER, "ts": "2026-01-07T08:00:00",
                    "action": "closed_by_user"}),
        json.dumps([1, 2]),
    ]
    log.write_text("\n".join(bad) + "\n")
    assert mpo.opened_today(log, date(2026, 1, 7)) == {"opened": False, "first": None}


def test_opened_today_on_a_missing_log_is_no():
    assert mpo.opened_today(Path("/nonexistent/open-log.jsonl"), date(2026, 1, 7)) == {
        "opened": False, "first": None}


# --- run(): the whole tick with stubs --------------------------------------------------------

def _run(tmp_path, urls, now=NINE, screens=SCREENS, opener_ok=True):
    calls = []

    def opener(uri, bounds):
        calls.append((uri, bounds))
        return opener_ok

    action = mpo.run(tmp_path, now, windows=lambda: urls, screens=lambda: screens,
                     opener=opener)
    return action, calls


def test_run_opens_on_the_laptop_and_logs_opened(tmp_path):
    action, calls = _run(tmp_path, [])
    page = (tmp_path / "output" / "morning-page" / "index.html").resolve().as_uri()
    assert action == "opened"
    assert calls == [(page, [-1512, 32, 0, 982])]
    assert mpo.opened_today(mpo.log_path(tmp_path), NINE.date())["opened"] is True


def test_run_with_the_page_open_does_not_call_the_opener(tmp_path):
    page = (tmp_path / "output" / "morning-page" / "index.html").resolve().as_uri()
    action, calls = _run(tmp_path, [page])
    assert action == "found_open" and calls == []


def test_run_after_an_open_today_and_a_close_leaves_it_closed(tmp_path):
    _run(tmp_path, [])
    action, calls = _run(tmp_path, [], now=datetime(2026, 1, 7, 9, 15))
    assert action == "closed_by_user" and calls == []


def test_run_logs_an_open_that_failed(tmp_path):
    action, _ = _run(tmp_path, [], opener_ok=False)
    assert action == "open_failed"
    assert mpo.opened_today(mpo.log_path(tmp_path), NINE.date())["opened"] is False


def test_run_outside_hours_writes_nothing(tmp_path):
    action, calls = _run(tmp_path, [], now=datetime(2026, 1, 7, 22, 0))
    assert action == "outside_hours" and calls == []
    assert not mpo.log_path(tmp_path).exists()


# --- the plist -------------------------------------------------------------------------------

def test_plist_runs_at_login_and_every_15_minutes_0700_to_1900():
    data = plistlib.loads(PLIST.read_bytes())
    assert data["RunAtLoad"] is True
    slots = [(e["Hour"], e["Minute"]) for e in data["StartCalendarInterval"]]
    want = [(h, m) for h in range(7, 19) for m in (0, 15, 30, 45)] + [(19, 0)]
    assert slots == want
    for e in data["StartCalendarInterval"]:
        assert set(e) == {"Hour", "Minute"}, e
    assert data["ProgramArguments"][1].endswith("tools/morning_page_open.py")


def test_plist_is_optional_and_its_logs_are_left_to_launchd():
    text = PLIST.read_text()
    assert "<!-- install: default" not in text
    data = plistlib.loads(PLIST.read_bytes())
    assert data["StandardOutPath"].endswith("tools/launchd/logs/morning-page-open.log")


# --- Fable r1 fixes (F2, F4, F5) ------------------------------------------------------------

def test_a_timed_out_query_is_permission_pending_and_opens_nothing(tmp_path):
    assert mpo.decide(mpo.PENDING, PAGE, False, NINE) == "permission_pending"
    action, calls = _run(tmp_path, mpo.PENDING)
    assert action == "permission_pending" and calls == []
    rows = [json.loads(x) for x in mpo.log_path(tmp_path).read_text().splitlines()]
    assert rows[-1]["action"] == "permission_pending"


def test_osascript_is_capped_so_an_unanswered_prompt_cannot_hang_the_job(monkeypatch):
    assert 60 <= mpo.OSA_TIMEOUT <= 120
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(mpo.subprocess, "run", fake_run)
    assert mpo.window_urls() == mpo.PENDING
    assert seen["timeout"] == mpo.OSA_TIMEOUT
    assert mpo.screen_list() is None


def test_a_failed_osascript_is_query_failed_not_pending(monkeypatch):
    monkeypatch.setattr(mpo.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(
        argv, 1, "", "execution error: Not authorized to send Apple events (-1743)"))
    assert mpo.window_urls() is None


def test_percent_encoding_differences_still_match():
    # Python's as_uri() escapes "+"; Chrome and Safari show it as typed.
    ours = "file:///Users/x/My%2BRepo/output/morning-page/index.html"
    browser = "file:///Users/x/My+Repo/output/morning-page/index.html"
    assert mpo.decide([browser], ours, False, NINE) == "found_open"


OSA = shutil.which("osascript")


@pytest.mark.skipif(OSA is None, reason="macOS only")
def test_a_browser_that_is_not_installed_is_skipped_not_a_failure(monkeypatch):
    # Real osascript, no browser touched: Application(name).running() throws -2700 for an
    # app that does not exist. Before the fix that failed every tick (Fable r1 F2).
    monkeypatch.setattr(mpo, "BROWSERS", ("NoSuchBrowserForTests",))
    assert mpo.window_urls() == []


@pytest.mark.skipif(OSA is None, reason="macOS only")
def test_opening_with_no_supported_browser_installed_fails_cleanly(monkeypatch):
    monkeypatch.setattr(mpo, "BROWSERS", ("NoSuchBrowserForTests",))
    assert mpo.open_window(PAGE, None) is False


# --- Codex 2228 (F1, F2) ---------------------------------------------------------------------

def test_a_failed_screen_query_still_opens_and_logs_opened_unplaced(tmp_path):
    action, calls = _run(tmp_path, [], screens=None)
    assert action == "opened_unplaced"
    assert len(calls) == 1 and calls[0][1] is None
    assert mpo.opened_today(mpo.log_path(tmp_path), NINE.date())["opened"] is True
    # Counted as opened, so a later tick with no tab is closed_by_user, not a reopen.
    action, calls = _run(tmp_path, [], now=datetime(2026, 1, 7, 9, 15), screens=None)
    assert action == "closed_by_user" and calls == []


def test_no_built_in_screen_is_opened_unplaced(tmp_path):
    external = [s for s in SCREENS if not s["builtin"]]
    action, _ = _run(tmp_path, [], screens=external)
    assert action == "opened_unplaced"


NODE = shutil.which("node")


def _jxa_in_node(script: str, apps: dict) -> str:
    """Run a JXA script body in node with a stub Application(): apps maps a name to
    'missing' (running() throws -2700), 'denied' (running() throws -1743), 'off',
    'broken' (running, but windows() throws), or a list of tab URLs (running, one
    window)."""
    stub = (
        "var APPS=" + json.dumps(apps) + ";"
        "function delay(){}"
        "function Application(n){var a=APPS[n];return {name:function(){return n;},"
        "running:function(){if(a==='missing'){var e=new Error('gone');e.errorNumber=-2700;throw e;}"
        "if(a==='denied'){var e=new Error('no');e.errorNumber=-1743;throw e;}return a!=='off';},"
        "windows:function(){if(a==='broken'){var e=new Error('mid');e.errorNumber=-1728;throw e;}"
        "return [{tabs:function(){return (a||[]).map(function(u){"
        "return {url:function(){return u;}};});}}];},"
        "activate:function(){},Window:function(){return {make:function(){"
        "return {activeTab:{}};}};}};}")
    r = subprocess.run([NODE, "-e", stub + "\nprocess.stdout.write(String(eval("
                        + json.dumps(script) + ")));"],
                       capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else "THREW:" + r.stderr.splitlines()[0]


@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize("apps,want", [
    ({"Google Chrome": [PAGE], "Safari": "missing"}, json.dumps([PAGE])),
    ({"Google Chrome": "missing", "Safari": "off"}, "[]"),
    # 2228.F2: an installed browser whose running() throws is not "not installed".
    ({"Google Chrome": "denied", "Safari": "off"}, "null"),
    ({"Google Chrome": "off", "Safari": "denied"}, "null"),
    # Fable r2 F5: a running browser whose window list throws midway is a failed query,
    # never a partial list (a partial list could hide the page and cause a blind open).
    ({"Google Chrome": [PAGE], "Safari": "broken"}, "null"),
])
def test_the_window_query_skips_only_a_missing_browser(apps, want):
    script = mpo._WINDOWS_JXA % json.dumps(list(mpo.BROWSERS))
    assert _jxa_in_node(script, apps) == want


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_opener_refuses_when_an_installed_browser_cannot_be_asked():
    script = mpo._OPEN_JXA % (json.dumps(list(mpo.BROWSERS)), json.dumps(PAGE), "null")
    # Chrome installed but off, Safari installed but cannot be asked: before 2228.F2 the
    # opener skipped Safari and opened a blind Chrome window.
    assert _jxa_in_node(script, {"Google Chrome": "off", "Safari": "denied"}).startswith("THREW")
    assert _jxa_in_node(script, {"Google Chrome": "missing", "Safari": "missing"}).startswith("THREW")
    assert _jxa_in_node(script, {"Google Chrome": "off", "Safari": "missing"}) == "ok"


# --- mutation run on 640da380 (org GO 17:12, 2026-12-02): the survivors, tested ------

def test_a_nonzero_osascript_exit_is_none_even_with_output_and_says_why(monkeypatch, capsys):
    # A failing osascript can still print something. The exit code decides, never stdout:
    # "[]" from a failed run must not read as "no browser windows" (an open would follow).
    monkeypatch.setattr(mpo.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(
        argv, 1, "[]", "execution error: Not authorized (-1743)"))
    assert mpo._osa("x") is None
    assert mpo.window_urls() is None
    assert "osascript failed: execution error: Not authorized (-1743)" in capsys.readouterr().err


def test_a_timed_out_osascript_says_so_on_stderr(monkeypatch, capsys):
    def fake_run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(mpo.subprocess, "run", fake_run)
    assert mpo._osa("x") == mpo.PENDING
    assert f"osascript timed out after {mpo.OSA_TIMEOUT} s" in capsys.readouterr().err


def test_the_screen_query_returns_the_screens_it_was_given(monkeypatch):
    screens = [{"x": 0, "y": 0, "w": 1512, "h": 982, "builtin": True}]
    monkeypatch.setattr(mpo, "_osa", lambda script: json.dumps(screens))
    assert mpo.screen_list() == screens
    for out in (mpo.PENDING, None, "", "not json"):
        monkeypatch.setattr(mpo, "_osa", lambda script, out=out: out)
        assert mpo.screen_list() is None


def _no_tick(monkeypatch):
    """main() must never reach a real tick in a test: a mutant that skips --status would
    otherwise run osascript and could open a real browser window."""
    calls = []
    monkeypatch.setattr(mpo, "run", lambda root, now: calls.append((root, now)) or "outside_hours")
    return calls


def test_status_prints_today_and_never_ticks(tmp_path, monkeypatch, capsys):
    calls = _no_tick(monkeypatch)
    now = datetime.now().astimezone()
    mpo.record(mpo.log_path(tmp_path), "found_open", now)
    assert mpo.main(["--repo-root", str(tmp_path), "--status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["opened"] is True and out["first"] == now.strftime("%H:%M")
    assert calls == []


def test_main_runs_one_tick_and_prints_its_action(tmp_path, monkeypatch, capsys):
    calls = _no_tick(monkeypatch)
    assert mpo.main(["--repo-root", str(tmp_path)]) == 0
    assert len(calls) == 1 and calls[0][0] == tmp_path.resolve()
    line = capsys.readouterr().out.strip()
    assert line.endswith(" outside_hours")
    assert datetime.fromisoformat(line.split(" ")[0]).tzinfo is not None


def _stub_bin(tmp_path):
    """A PATH dir whose osascript and open only append to a marker file. A subprocess of
    the real script then cannot reach the system's osascript or open a browser, even under
    a mutant that skips --status and runs a real tick (Codex 2270 P0, 2026-12-02)."""
    bin_dir, marker = tmp_path / "stub-bin", tmp_path / "REAL-RUN-MARKER"
    bin_dir.mkdir()
    for name in ("osascript", "open"):
        f = bin_dir / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> "{marker}"\nexit 0\n')
        f.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin"}
    return env, marker


def test_the_script_runs_main_when_executed(tmp_path):
    env, marker = _stub_bin(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    p = subprocess.run([sys.executable, str(TOOLS / "morning_page_open.py"),
                        "--repo-root", str(root), "--status"],
                       capture_output=True, text=True, timeout=60, env=env)
    assert not marker.exists(), f"the script reached osascript or open: {marker.read_text()}"
    assert p.returncode == 0
    assert json.loads(p.stdout) == {"opened": False, "first": None}


def test_the_stub_bin_catches_an_osascript_call(tmp_path):
    # The guard above must be able to fail. The script's only way out to the system is
    # _osa, so call _osa alone through the stub PATH and check the stub saw it. No tick, no
    # opener: if the stub were bypassed, the system osascript would get the inert script
    # "1" and this test would fail on the missing marker, with nothing opened (Fable 6.F1).
    env, marker = _stub_bin(tmp_path)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import morning_page_open as m; "
            "print(repr(m._osa('1')))")
    p = subprocess.run([sys.executable, "-c", code, str(TOOLS)],
                       capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 0, p.stderr
    assert marker.exists() and marker.read_text().startswith("osascript -l JavaScript -e 1")
