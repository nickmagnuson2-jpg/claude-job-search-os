#!/usr/bin/env python3
"""Print a screen-authored deck to a single 16:9 PDF, one slide per page.

PROMOTED from an engagement's scripts/ directory on 2026-09-21. It carried its own
byte-identical copy of Chrome discovery; that mechanism now lives in
tools/chrome_runner.py and this module keeps only its POLICY: the print CSS that turns
1280x720 screen boxes into pages, and what counts as a produced PDF.

THE CRAFT REFUSAL (S6, swarm 121426). A real deck was printed with raw Chrome and
never ran check_deck_craft.py; its exit 2 was found after the deck was built. This is the one tool that writes a deck PDF,
so the refusal lives here and every caller gets it: craft must exit 0, or the caller
passes --override-reason with a written reason, which is appended to
deck-overrides.jsonl beside the PDF. Exit 2 with no PDF written otherwise.
"""


from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

# A script in tools/ already has tools/ on sys.path, so these are plain sibling imports.
# The browser is located AND invoked through the shared runner: importing only
# find_chrome and then hand-rolling the subprocess call would leave the base flags
# duplicated here, which is half the duplication this promotion exists to remove.
sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too (S2b, 2026-11-25)
from chrome_runner import ChromeNotFound, require_chrome, run as chrome_run

W, H = 1280, 720
PRINT_TIMEOUT = 120   # seconds

PRINT_CSS = """
<style>
  @page { size: %dpx %dpx; margin: 0; }
  html, body { background: #fff !important; margin: 0 !important; padding: 0 !important; }
  .slide {
    margin: 0 !important;
    box-shadow: none !important;
    break-after: page;
    page-break-after: always;
  }
  .slide:last-of-type { break-after: auto; page-break-after: auto; }
  /* Chrome drops background fills when printing unless this is set, and every tinted
     callout and every chart bar on these pages IS a background fill. */
  * { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
</style>
""" % (W, H)




CRAFT = Path(__file__).resolve().parent / "check_deck_craft.py"
OVERRIDE_LOG = "deck-overrides.jsonl"


def find_frame(deck: Path) -> Path | None:
    """The frame.yaml that craft's B11 and F15 read for this deck, or None.

    Craft on its own looks only beside the deck, so a deck built from a folder below
    output/<slug>/ (deck/, renders/, a v2/ copy) ran both rules CANNOT_RUN. This looks
    in the deck's folder, then each parent, and stops at output/<slug>/: a frame above
    the slug belongs to no one deck. A deck outside any output/ folder gets only its
    own folder, which is what craft already does.
    """
    here = deck.resolve().parent
    chain = [here, *here.parents]
    stop = next((i for i, p in enumerate(chain) if p.parent.name == "output"), 0)
    for folder in chain[: stop + 1]:
        candidate = folder / "frame.yaml"
        if candidate.is_file():
            return candidate
    return None


def run_craft(deck: Path, frame: Path | None = None) -> tuple[int, list[str], str]:
    """Run check_deck_craft.py on the deck. Returns (exit code, FAIL rule ids, output).

    frame is passed as --frame; when it is None, find_frame(deck) supplies it, and with
    no frame found no flag is passed (craft then reports B11 and F15 CANNOT_RUN).

    The rule ids come from its --json output. When that output does not parse, the list
    is empty and the exit code still decides: the gate never reads a missing list as a
    pass.
    """
    if frame is None:
        frame = find_frame(deck)
    frame_args = ["--frame", str(frame)] if frame is not None else []
    proc = subprocess.run(
        [sys.executable, str(CRAFT), str(deck), *frame_args, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    failed: list[str] = []
    try:
        data = json.loads(proc.stdout)
        failed = [r["rule"] for r in data.get("results", []) if r.get("state") == "FAIL"]
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return proc.returncode, failed, proc.stdout + proc.stderr


def gate_decision(craft_exit: int, override_reason: str | None) -> tuple[bool, bool]:
    """Return (allowed, overridden). The one place the refusal is decided.

    Craft exit 0 prints. Any other exit (2: a FAIL; 4: craft could not read the deck)
    prints only with a non-blank written reason, and that print is an override.
    """
    if craft_exit == 0:
        return True, False
    if override_reason is not None and override_reason.strip():
        return True, True
    return False, False


def log_override(out_pdf: Path, deck: Path, craft_exit: int, failed: list[str],
                 reason: str) -> Path:
    """Append one JSON line recording the override beside the PDF; return the log path."""
    log = out_pdf.parent / OVERRIDE_LOG
    row = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "deck": str(deck),
        "deck_sha256": hashlib.sha256(deck.read_bytes()).hexdigest(),
        "pdf": str(out_pdf),
        "craft_exit": craft_exit,
        "failed_rules": failed,
        "reason": reason.strip(),
    }
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return log


def refusal_message(craft_exit: int, failed: list[str], out: Path) -> str:
    return (
        "REFUSED: check_deck_craft.py exited %d (FAIL: %s); no PDF written to %s. "
        "Fix the deck, or rerun with --override-reason \"<why this deck ships anyway>\", "
        "which is logged to %s beside the PDF."
        % (craft_exit, ", ".join(failed) or "see craft output", out, OVERRIDE_LOG))


def is_whole_pdf(path: Path) -> bool:
    """True when the file starts as a PDF and has the end marker a finished PDF carries."""
    if not path.is_file():
        return False
    data = path.read_bytes()
    return data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]


def write_print_page(deck: Path) -> Path:
    """Write the deck plus the print CSS to a hidden file beside the deck; return its path.

    Beside the deck, so relative images, stylesheets and fonts resolve as they do when the
    deck is opened. A <base> tag in a temporary folder would have to be placed in the head
    by parsing the deck, and would override or break a <base> the deck already has. The
    caller removes the file; a killed run can leave one .deckpdf-*.html behind.
    """
    # Absolute, not resolved: a symlinked deck's assets are beside the name it was given.
    folder = Path(os.path.abspath(deck)).parent
    # The first <title> in a document wins, so this one names only a deck without its own.
    # Without it the PDF's title would be the temporary file's name.
    page_html = (deck.read_text(encoding="utf-8") + PRINT_CSS
                 + "<title>" + html.escape(deck.stem) + "</title>\n")
    fd, name = tempfile.mkstemp(prefix=".deckpdf-", suffix=".html", dir=folder)
    page = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(page_html)
    except BaseException:
        page.unlink(missing_ok=True)
        raise
    return page


def pdf_target(out: Path) -> Path:
    """The file print_pdf replaces: the one a symlink names, not the link. realpath also drops
    "nosuch/.." where exists() says there is no such file, so a check of `out` asks this path."""
    return Path(os.path.realpath(out))


def print_pdf(deck: Path, out: Path, chrome: str) -> int:
    """Print the deck to `out` with Chrome. 0 only when this run wrote a whole PDF there.

    Chrome prints to a new file beside `out`, which replaces `out` only when it is a whole
    PDF. So a PDF from an earlier run is never counted as this run's, and a failed run
    leaves it as it was.
    """
    target = pdf_target(out)
    fresh = target.with_name(".%s.%s.printing.pdf" % (target.stem, uuid.uuid4().hex[:8]))
    try:
        page = write_print_page(deck)
    except OSError as exc:
        print("cannot write the print page in %s: %s" % (deck.parent, exc), file=sys.stderr)
        return 1
    try:
        try:
            proc = chrome_run(
                chrome,
                ["--no-pdf-header-footer", "--virtual-time-budget=6000",
                 "--print-to-pdf=" + str(fresh), page.as_uri()],
                timeout=PRINT_TIMEOUT)
            ending, stderr = "exit %d" % proc.returncode, proc.stderr
        except subprocess.TimeoutExpired as exc:
            ending, stderr = "timed out after %d s" % PRINT_TIMEOUT, exc.stderr or ""
            if isinstance(stderr, bytes):   # a timeout carries bytes even in text mode
                stderr = stderr.decode("utf-8", errors="replace")
        # A zero-byte or absent PDF after a zero exit is the shape this repo names most
        # often: the command returned, so the work is assumed done. Check the artifact,
        # not the exit code, in both directions.
        if not is_whole_pdf(fresh):
            print("Chrome produced no PDF (%s)\n%s" % (ending, stderr[-800:]),
                  file=sys.stderr)
            return 1
        try:
            os.replace(fresh, target)
        except OSError as exc:
            print("cannot write %s: %s" % (out, exc), file=sys.stderr)
            return 1
        return 0
    finally:
        fresh.unlink(missing_ok=True)
        page.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("deck")
    ap.add_argument("--out", required=True)
    ap.add_argument("--chrome")
    ap.add_argument("--override-reason", default=None,
                    help="print even though check_deck_craft.py did not exit 0; "
                         "the reason is logged to deck-overrides.jsonl beside the PDF")
    ap.add_argument("--frame", default=None,
                    help="the frame.yaml craft's B11 and F15 read; default: the nearest "
                         "frame.yaml from the deck's folder up to output/<slug>/")
    args = ap.parse_args(argv)

    # Relative paths resolve from the CALLER'S cwd. The engagement-local original
    # resolved them against its own directory, which was right when the script lived
    # beside the deck and produces a doubled path now that it lives in tools/.
    deck = Path(args.deck)
    if not deck.exists():
        print("cannot read " + str(deck), file=sys.stderr)
        return 4

    out = Path(args.out)
    if not out.is_absolute():
        out = deck.parent / out

    # The same file, not the same spelling: a symlink, a hard link or another letter case
    # on this disk names the deck too, and the PDF would replace it.
    target = pdf_target(out)
    if target.exists() and target.samefile(deck):
        print("REFUSED: --out %s names the deck itself; the PDF would replace it. "
              "Give the PDF another name." % out, file=sys.stderr)
        return 2

    frame = Path(args.frame) if args.frame else None
    if frame is not None and not frame.is_file():
        print("cannot read --frame " + str(frame), file=sys.stderr)
        return 4

    craft_exit, failed, _ = run_craft(deck, frame=frame)
    allowed, overridden = gate_decision(craft_exit, args.override_reason)
    if not allowed:
        print(refusal_message(craft_exit, failed, out), file=sys.stderr)
        return 2

    try:
        chrome = require_chrome(args.chrome)
    except ChromeNotFound as exc:
        print(str(exc), file=sys.stderr)
        return 4

    rc = print_pdf(deck, out, chrome)
    if rc != 0:
        return rc
    if overridden:
        log = log_override(out, deck, craft_exit, failed, args.override_reason)
        print("OVERRIDE: craft exit %d (FAIL: %s) printed anyway; reason logged to %s"
              % (craft_exit, ", ".join(failed) or "-", log), file=sys.stderr)
    print("wrote %s, %.1f KB" % (out, out.stat().st_size / 1024))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
