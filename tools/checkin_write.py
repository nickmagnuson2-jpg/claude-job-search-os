#!/usr/bin/env python3
"""checkin_write.py -- write a session's log entry, then print its check-in message.

Check-ins typed by hand were often refused by tools/check_sendmessage_checkin.py: the log was
behind, or a clock time was guessed. Here one command does
both steps in the right order: the entry goes to the workstream file through
workstream_write.add_section, which stamps the clock's time, and the printed message is judged
by that hook's own `judge` first, so a message the hook would refuse is never logged or printed.

  PYTHONIOENCODING=utf-8 python3 tools/checkin_write.py --file data/workstreams/<name>.md \\
      --who S3 --title "..." --changed "..." [--uncommitted "..."] [--blocked "..."]

Prints the message alone on stdout; send it with SendMessage. Exit 0 logged and printed,
2 refused with nothing written (the reason is on stderr).
While an organizer's HOLD is on record no log may be written, so nothing is written and the
message says "(3) unlogged: held", the form the hook accepts then.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_sendmessage_checkin as hook  # noqa: E402
import workstream_write as ww  # noqa: E402


def message(who: str, stamp: str, changed: str, uncommitted: str, blocked: str,
            held: bool = False) -> str:
    return (f"{who} check-in, {stamp} by `date`\n(1) changed: {changed}\n"
            f"(2) uncommitted: {uncommitted}\n(3) unlogged: {'held' if held else 'none'}\n"
            f"(4) blocked on: {blocked}")


def checkin(path: Path, who: str, title: str, changed: str, uncommitted: str = "none",
            blocked: str = "nothing", held: bool | None = None) -> str:
    """Log the entry and return the message. Raises ww.WriteError with nothing written."""
    held = hook._hold_now() if held is None else held
    values = [" ".join(v.split()) for v in (who, title, changed, uncommitted, blocked)]
    if not all(values):
        raise ww.WriteError("empty_value", "--who, --title, --changed, --uncommitted and "
                            "--blocked each need text")
    who, title, changed, uncommitted, blocked = values

    def build(stamp: str) -> str:
        return message(who, stamp, changed, uncommitted, blocked, held)

    stamp = ww._now().strftime(ww.STAMP_FMT)
    bad = hook.judge(build(stamp), hold=lambda: held)
    if bad:
        raise ww.WriteError(bad, hook.FIX[bad])
    if held:
        return build(stamp)
    body = f"- Changed: {changed}\n- Uncommitted: {uncommitted}\n- Blocked on: {blocked}"
    heading = ww.add_section(path, f"{who}: {title}", body)["heading"]
    return build(heading.removeprefix("## ")[:16])      # the log entry's own time


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", required=True, help="the workstream file that holds the log")
    for name in ("who", "title", "changed"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--uncommitted", default="none")
    ap.add_argument("--blocked", default="nothing")
    a = ap.parse_args(argv)
    try:
        print(checkin(Path(a.file), a.who, a.title, a.changed, a.uncommitted, a.blocked))
    except ww.WriteError as e:
        print(f"REFUSED ({e.code}): {e}. Nothing was written.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
