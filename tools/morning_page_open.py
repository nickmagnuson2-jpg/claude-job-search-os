#!/usr/bin/env python3
"""Put the morning page on the laptop screen when no window shows it (dash-1202, unit 1).

Run by launchd (com.nickmagnuson.jobsearch.morning-page-open) at login and every 15
minutes from 07:00 to 19:00. Each tick:

  1. outside 07:00-19:00: do nothing, write nothing;
  2. ask Chrome and Safari (only the ones already running) for the URL of every tab;
  3. a tab shows output/morning-page/index.html: log found_open;
  4. the page was opened or found open earlier today and is gone now: Nick closed it,
     so log closed_by_user and leave it closed (REOPEN_AFTER_CLOSE, org ruling 12-02);
  5. otherwise open it in a new window placed on the built-in display and log opened
     (or open_failed).

What it writes: one JSON line per tick in output/morning-page/open-log.jsonl, shape
{"v": 1, "writer": "morning_page_open", "ts": <ISO with offset>, "action": <str>}.
opened_today() reads only lines in that shape; /standup is its reader.

A failed window query (osascript error, e.g. the Automation permission not yet granted)
logs query_failed and opens nothing: opening blind would stack a window every tick.
The first real run triggers macOS Automation prompts for the browsers (see INSTALL).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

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
SEEN = ("opened", "found_open")
OSA_TIMEOUT = 20


# --------------------------------------------------------------------------- pure logic

def _bare(url: str) -> str:
    """The URL without query or fragment, so a reload or an anchor still matches."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def decide(urls, page_uri: str, opened_before: bool, now: datetime) -> str:
    """One of outside_hours, query_failed, found_open, closed_by_user, open."""
    if not (OPEN_FROM <= now.time().replace(second=0, microsecond=0) <= OPEN_UNTIL):
        return "outside_hours"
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

_WINDOWS_JXA = """
var names = %s, out = [];
for (var i = 0; i < names.length; i++) {
  var app = Application(names[i]);
  if (!app.running()) continue;
  var ws = app.windows();
  for (var w = 0; w < ws.length; w++) {
    var tabs = ws[w].tabs();
    for (var t = 0; t < tabs.length; t++) out.push(tabs[t].url() || "");
  }
}
JSON.stringify(out);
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
var names = %s, uri = %s, b = %s, app = null;
for (var i = 0; i < names.length; i++) {
  if (Application(names[i]).running()) { app = Application(names[i]); break; }
}
if (app === null) { app = Application(names[0]); app.activate(); delay(2); }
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
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        print(f"osascript failed: {p.stderr.strip()[:300]}", file=sys.stderr)
        return None
    return p.stdout.strip()


def window_urls():
    """URLs of every tab in running Chrome and Safari windows; [] when neither runs;
    None when the query failed."""
    out = _osa(_WINDOWS_JXA % json.dumps(list(BROWSERS)))
    try:
        urls = json.loads(out) if out is not None else None
    except ValueError:
        return None
    return urls if isinstance(urls, list) else None


def screen_list():
    out = _osa(_SCREENS_JXA)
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
        action = "opened" if opener(page_uri, laptop_bounds(screens())) else "open_failed"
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
