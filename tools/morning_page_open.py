#!/usr/bin/env python3
"""Put the morning page on the laptop screen when no window shows it (dash-1202, unit 1).

Run by launchd (com.nickmagnuson.jobsearch.morning-page-open) at login and every 15
minutes from 07:00 to 19:00. Each tick:

  1. outside 07:00-19:00: do nothing, write nothing;
  2. ask Chrome and Safari (only the ones already running) for the URL of every tab;
  3. a tab shows output/morning-page/index.html: log found_open;
  4. the page was opened or found open earlier today and is gone now: Nick closed it,
     so log closed_by_user and leave it closed (REOPEN_AFTER_CLOSE, org ruling 12-02);
  5. otherwise open it in a new window placed on the built-in display and log opened;
     opened_unplaced when no bounds were found (the browser picks the display), or
     open_failed.

What it writes: one JSON line per tick in output/morning-page/open-log.jsonl, shape
{"v": 1, "writer": "morning_page_open", "ts": <ISO with offset>, "action": <str>}.
opened_today() reads only lines in that shape. Reader: `--status` prints it for today. No
skill reads it yet: wiring it into /standup is knowledge-base swarm 120226 L3 Run 2
unit 14, so until that lands a query_failed or open_failed streak is seen only here.

A browser that is not installed is skipped. A RUNNING browser whose window query fails
(e.g. its Automation permission denied) makes the tick query_failed and opens nothing:
the page might be in that browser, and opening blind would stack a window every tick.
The first real run raises the macOS Automation prompt once per running browser; macOS
asks on behalf of the process launchd runs, so answer it from a launchd run (the plist
comment says how). OSA_TIMEOUT (120 s) waits for that answer; a tick that times out logs
permission_pending and opens nothing.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parent.parent
PAGE_REL = Path("output") / "morning-page" / "index.html"
LOG_REL = Path("output") / "morning-page" / "open-log.jsonl"
WRITER = "morning_page_open"
SCHEMA_V = 1
OPEN_FROM = time(7, 0)
OPEN_UNTIL = time(19, 0)
REOPEN_AFTER_CLOSE = False
BROWSERS = ("Google Chrome", "Safari")
SEEN = ("opened", "opened_unplaced", "found_open")
# Long enough for Nick to answer a first-run Automation prompt, capped so a prompt
# nobody answers cannot hang the launchd job: on expiry the tick logs
# permission_pending (Fable r1 F4, org ruling 2026-12-02).
OSA_TIMEOUT = 120
PENDING = "permission_pending"


# --------------------------------------------------------------------------- pure logic

def _bare(url: str) -> str:
    """The URL without query or fragment, so a reload or an anchor still matches, and
    with its path unquoted: Python's as_uri() escapes + ( ) @ , = ! where the browsers
    leave them as typed (Fable r1 F5)."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, unquote(p.path), "", ""))


def decide(urls, page_uri: str, opened_before: bool, now: datetime) -> str:
    """One of outside_hours, permission_pending, query_failed, found_open,
    closed_by_user, open. `urls` is the tab list, None (query failed) or PENDING
    (osascript timed out, most likely an unanswered Automation prompt)."""
    if not (OPEN_FROM <= now.time().replace(second=0, microsecond=0) <= OPEN_UNTIL):
        return "outside_hours"
    if urls == PENDING:
        return PENDING
    if urls is None:
        return "query_failed"
    want = _bare(page_uri)
    if any(_bare(u) == want for u in urls):
        return "found_open"
    if opened_before and not REOPEN_AFTER_CLOSE:
        return "closed_by_user"
    return "open"


def laptop_bounds(screens):
    """AppleScript window bounds [left, top, right, bottom] filling the built-in display's
    visible frame, or None. Screens come from AppKit (bottom-left origin, y up); bounds
    are top-left from the main screen (y down): top = mainH - (y + h)."""
    for s in screens or ():
        if s.get("builtin"):
            left, top = int(s["x"]), int(s["mainH"] - (s["y"] + s["h"]))
            return [left, top, left + int(s["w"]), top + int(s["h"])]
    return None


def log_path(root: Path) -> Path:
    return Path(root) / LOG_REL


def record(log: Path, action: str, now: datetime) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    ts = (now if now.tzinfo else now.astimezone()).isoformat(timespec="seconds")
    row = {"v": SCHEMA_V, "writer": WRITER, "ts": ts, "action": action}
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _rows(log: Path):
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not (isinstance(r, dict) and r.get("writer") == WRITER
                and r.get("v") == SCHEMA_V and isinstance(r.get("action"), str)):
            continue
        try:
            ts = datetime.fromisoformat(str(r.get("ts")))
        except ValueError:
            continue
        yield ts, r["action"]


def opened_today(log: Path, today: date) -> dict:
    """{"opened": bool, "first": "HH:MM" or None}: was the page opened or found open on
    `today` (local date of the tick). Reads only lines in this writer's shape."""
    times = sorted(ts for ts, action in _rows(Path(log))
                   if action in SEEN and ts.date() == today)
    return {"opened": bool(times), "first": times[0].strftime("%H:%M") if times else None}


# --------------------------------------------------------------------------- macOS side

# Per browser (Fable r1 F2, Codex 2228.F2): Application(name).running() throws
# errorNumber -2700 for an app that is not installed, which is skipped. Any other throw,
# from running() or from the tab query, makes the whole answer null (query_failed):
# an installed browser we cannot ask could be showing the page.
_WINDOWS_JXA = """
var names = %s, out = [], failed = false;
for (var i = 0; i < names.length; i++) {
  var app, running;
  try { app = Application(names[i]); running = app.running(); }
  catch (e) { if (e.errorNumber === -2700) continue; failed = true; continue; }
  if (!running) continue;
  try {
    var ws = app.windows();
    for (var w = 0; w < ws.length; w++) {
      var tabs = ws[w].tabs();
      for (var t = 0; t < tabs.length; t++) out.push(tabs[t].url() || "");
    }
  } catch (e) { failed = true; }
}
JSON.stringify(failed ? null : out);
"""

_SCREENS_JXA = """
ObjC.import("AppKit"); ObjC.import("CoreGraphics");
var scr = $.NSScreen.screens, mainH = scr.objectAtIndex(0).frame.size.height, out = [];
for (var i = 0; i < scr.count; i++) {
  var s = scr.objectAtIndex(i), f = s.visibleFrame;
  var id = ObjC.unwrap(s.deviceDescription.objectForKey("NSScreenNumber"));
  out.push({builtin: !!$.CGDisplayIsBuiltin(id), x: f.origin.x, y: f.origin.y,
            w: f.size.width, h: f.size.height, mainH: mainH});
}
JSON.stringify(out);
"""

_OPEN_JXA = """
var names = %s, uri = %s, b = %s, app = null, installed = null;
for (var i = 0; i < names.length; i++) {
  var a, r;
  try { a = Application(names[i]); r = a.running(); }
  catch (e) { if (e.errorNumber === -2700) continue; throw e; }
  if (installed === null) installed = a;
  if (r) { app = a; break; }
}
if (app === null) {
  if (installed === null) throw new Error("no supported browser installed");
  app = installed; app.activate(); delay(2);
}
var w;
if (app.name() === "Safari") {
  app.Document().make(); w = app.windows[0]; w.currentTab.url = uri;
} else {
  w = app.Window().make(); w.activeTab.url = uri;
}
if (b) { w.bounds = {x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1]}; }
"ok";
"""


def _osa(script: str):
    try:
        p = subprocess.run(["osascript", "-l", "JavaScript", "-e", script],
                           capture_output=True, text=True, timeout=OSA_TIMEOUT)
    except subprocess.TimeoutExpired:
        print(f"osascript timed out after {OSA_TIMEOUT} s", file=sys.stderr)
        return PENDING
    except OSError:
        return None
    if p.returncode != 0:
        print(f"osascript failed: {p.stderr.strip()[:300]}", file=sys.stderr)
        return None
    return p.stdout.strip()


def window_urls():
    """URLs of every tab in running Chrome and Safari windows; [] when neither runs;
    None when the query failed; PENDING when osascript timed out."""
    out = _osa(_WINDOWS_JXA % json.dumps(list(BROWSERS)))
    if out == PENDING:
        return PENDING
    try:
        urls = json.loads(out) if out is not None else None
    except ValueError:
        return None
    return urls if isinstance(urls, list) else None


def screen_list():
    out = _osa(_SCREENS_JXA)
    if out == PENDING:
        return None
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


def open_window(uri: str, bounds) -> bool:
    script = _OPEN_JXA % (json.dumps(list(BROWSERS)), json.dumps(uri), json.dumps(bounds))
    return _osa(script) == "ok"


# --------------------------------------------------------------------------- the tick

def run(root: Path, now: datetime, windows=window_urls, screens=screen_list,
        opener=open_window) -> str:
    root = Path(root)
    log = log_path(root)
    page_uri = (root / PAGE_REL).resolve().as_uri()
    if decide([], page_uri, False, now) == "outside_hours":
        return "outside_hours"
    before = opened_today(log, now.date())["opened"]
    action = decide(windows(), page_uri, before, now)
    if action == "open":
        # No bounds (screen query failed, or no built-in display, e.g. lid closed): the
        # page still opens, wherever the browser puts it, and the log says so
        # (Codex 2228.F1, org ruling 2026-12-02).
        bounds = laptop_bounds(screens())
        if not opener(page_uri, bounds):
            action = "open_failed"
        else:
            action = "opened" if bounds else "opened_unplaced"
    record(log, action, now)
    return action


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    ap.add_argument("--status", action="store_true",
                    help="print opened_today() for today as JSON and exit")
    a = ap.parse_args(argv)
    root = Path(a.repo_root).resolve()
    now = datetime.now().astimezone()
    if a.status:
        print(json.dumps(opened_today(log_path(root), now.date())))
        return 0
    action = run(root, now)
    print(f"{now.isoformat(timespec='seconds')} {action}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
