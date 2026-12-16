#!/usr/bin/env python3
"""Build a deck's PDF from its HTML in one command: craft, geometry, PDF, PDF page check,
final name, page PNGs, downstream number sync.

WHY (S6, swarm 121426). A real deck went out through a one-off build.py, a render.sh
and a raw Chrome print. Neither deck check ran before the PDF existed (craft exit 2 found
afterwards); print overflow was looked for by viewing pdftoppm rasters by hand after each
edit; the PDF was renamed to its final name by hand; and the draft email kept numbers the
deck had dropped. Each step existed as a tool or a habit. This is the order, written once.

THE STEPS, in the order STEPS gives them (the only place the order lives):

  craft      tools/check_deck_craft.py through deck_to_pdf.run_craft, given --frame or
             the nearest frame.yaml up to output/<slug>/ (deck_to_pdf.find_frame), so B11
             and F15 run on a deck built below the slug folder. BLOCKS: the PDF is
             printed only when craft exits 0, or with --override-reason, which
             deck_to_pdf.log_override records beside the PDF. deck_to_pdf.gate_decision
             makes that call, so this command and a direct deck_to_pdf run cannot disagree.
  geometry   tools/check_deck_geometry.py. REPORTED, does not block: until it measures every
             slide (swarm 121426 S8) its result covers part of the deck.
  pdf        deck_to_pdf.print_pdf to a temporary name in the output folder. BLOCKS when no
             PDF comes out.
  pdf_check  the printed PDF itself, since print layout is not screen layout. BLOCKS on:
             a page count other than the slide count, a page that is not 1280x720, a blank
             page, or slide text that pdftotext cannot find on that slide's own page (text
             clipped at the page edge, or pushed onto the next page).
  final      the checked PDF is moved to --out. Nothing is written under the final name
             unless every blocking step passed; a PDF that fails pdf_check is kept beside it
             as <name>.rejected.pdf for viewing.
  render     one PNG per PDF page (pdftoppm, 96 dpi, so 1280x720), from the final PDF, or
             from the rejected one so the failure can be seen. REPORTED. The PNGs come
             from the PDF and not from a browser screenshot of the HTML: the PDF is what
             ships, and a screenshot of a viewer deck (only the .active slide displayed)
             is blank for every slide but the first (measured on a real viewer deck).
  sync       tools/deck_sync.py against each --against file (draft email, speaker notes).
             REPORTED: every number there that the deck does not say.

Exit codes: 0 all steps clean; 1 the final PDF was written but a reported step was not
clean (geometry, render or sync); 2 a blocking step refused, so no final PDF; 4 bad input.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/deck_build.py <deck.html> --out <final.pdf>
      [--against <email.md>] [--against <notes.md>] [--png-dir <dir>]
      [--override-reason "<why>"] [--report <run.md>] [--chrome <path>] [--frame <frame.yaml>]
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too
import deck_sync
import deck_to_pdf
import render_slides
from chrome_runner import ChromeNotFound, require_chrome
from count_report import format_line

GEOMETRY = Path(__file__).resolve().parent / "check_deck_geometry.py"
STEPS = ("craft", "geometry", "pdf", "pdf_check", "final", "render", "sync")
BLOCKING = frozenset({"craft", "pdf", "pdf_check", "final"})
PAGE_PTS = (960.0, 540.0)    # 1280x720 CSS px at 96 dpi, in PDF points
PAGE_TOL = 1.0
BLANK_MIN_LEVEL = 250        # a page whose darkest pixel is lighter than this is blank


# ---------------------------------------------------------------------------
# pdf_check
# ---------------------------------------------------------------------------

def tokens(text: str) -> Counter:
    """Words as a reader sees them: NFKC folded (ligatures), case folded (CSS uppercase),
    letters and digits split apart, because pdftotext joins a superscript footnote mark to
    the word before it ("test" + <sup>1</sup> extracts as "test1")."""
    return Counter(re.findall(r"[a-z]+|[0-9]+", unicodedata.normalize("NFKC", text).lower()))


def missing_tokens(slide_text: str, page_text: str) -> list[str]:
    """Words the slide's HTML holds that its PDF page does not, counted with repeats."""
    return sorted((tokens(slide_text) - tokens(page_text)).elements())


def _poppler(tool: str, args: list[str]) -> subprocess.CompletedProcess:
    exe = shutil.which(tool)
    if not exe:
        raise FileNotFoundError(f"{tool} not found (install poppler)")
    return subprocess.run([exe, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def pdf_info(pdf: Path) -> tuple[int, tuple[float, float] | None]:
    out = _poppler("pdfinfo", [str(pdf)]).stdout
    pages = re.search(r"^Pages:\s+(\d+)", out, re.M)
    size = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+) pts", out, re.M)
    return (int(pages.group(1)) if pages else 0,
            (float(size.group(1)), float(size.group(2))) if size else None)


def page_text(pdf: Path, page: int) -> str:
    return _poppler("pdftotext", ["-f", str(page), "-l", str(page), "-layout",
                                  str(pdf), "-"]).stdout


def page_is_blank(pdf: Path, page: int) -> bool:
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        stem = Path(td) / "p"
        _poppler("pdftoppm", ["-f", str(page), "-l", str(page), "-r", "24", "-gray",
                              "-png", str(pdf), str(stem)])
        pngs = sorted(Path(td).glob("p*.png"))
        if not pngs:
            raise RuntimeError(f"pdftoppm wrote no raster for page {page}")
        with Image.open(pngs[0]) as im:
            lo, _hi = im.convert("L").getextrema()
    return lo >= BLANK_MIN_LEVEL


def render_pdf_pages(pdf: Path, target: Path, stem: str) -> list[Path]:
    """Rasterize every PDF page to target/<stem>-s<N>.png at 96 dpi; return the paths."""
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob(f"{stem}-s*.png"):
        old.unlink()
    with tempfile.TemporaryDirectory() as td:
        _poppler("pdftoppm", ["-r", "96", "-png", str(pdf), str(Path(td) / "p")])
        pages = sorted(Path(td).glob("p-*.png"), key=lambda q: int(q.stem.split("-")[-1]))
        written = []
        for i, src in enumerate(pages, start=1):
            dest = target / f"{stem}-s{i}.png"
            shutil.move(str(src), dest)
            written.append(dest)
    return written


def size_ok(size: tuple[float, float] | None) -> bool:
    return size is not None and all(abs(a - b) <= PAGE_TOL for a, b in zip(size, PAGE_PTS))


def check_pdf_pages(html: str, pdf: Path) -> list[str]:
    """Every problem with the printed PDF. An empty list is a pass."""
    texts = render_slides.slide_texts(html, sup="glue")
    pages, size = pdf_info(pdf)
    problems = []
    if pages != len(texts):
        problems.append(f"{pages} PDF pages for {len(texts)} slides "
                        "(a page count above the slide count is content spilling over)")
    if not size_ok(size):
        problems.append(f"page size {size} pts, expected {PAGE_PTS} (1280x720 px)")
    for i in range(1, pages + 1):
        if page_is_blank(pdf, i):
            problems.append(f"page {i} is blank")
    for i, text in enumerate(texts, start=1):
        if i > pages:
            break
        miss = missing_tokens(text, page_text(pdf, i))
        if miss:
            shown = ", ".join(miss[:12]) + (" ..." if len(miss) > 12 else "")
            problems.append(f"page {i}: {len(miss)} word(s) of slide {i} not on its page "
                            f"(clipped or moved): {shown}")
    return problems


# ---------------------------------------------------------------------------
# the build
# ---------------------------------------------------------------------------

def run_geometry(deck: Path, chrome: str | None) -> tuple[int, str]:
    cmd = [sys.executable, str(GEOMETRY), str(deck)]
    if chrome:
        cmd += ["--chrome", chrome]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def build(deck: Path, out: Path, against: list[Path], png_dir: Path | None,
          override_reason: str | None, chrome: str | None,
          frame: Path | None = None) -> dict:
    """Run STEPS in order. Returns {"steps": {name: {"exit", "detail"}}, "exit": int, ...}."""
    steps: dict[str, dict] = {}
    html = deck.read_text(encoding="utf-8")
    tmp_pdf = out.with_name("." + out.stem + ".building.pdf")
    rejected = out.with_name(out.stem + ".rejected.pdf")
    blocked = False
    overridden = False
    printed: Path | None = None    # the PDF this run produced: final, or rejected
    rejected.unlink(missing_ok=True)   # a rejected PDF from an earlier run is not this run's
    craft_exit, failed = 0, []
    if frame is None:
        frame = deck_to_pdf.find_frame(deck)
    frame_note = (f"frame: {frame}" if frame is not None
                  else "frame: none, so B11 and F15 cannot run")

    for step in STEPS:
        if step == "craft":
            craft_exit, failed, _ = deck_to_pdf.run_craft(deck, frame=frame)
            allowed, overridden = deck_to_pdf.gate_decision(craft_exit, override_reason)
            detail = "FAIL: " + (", ".join(failed) or "-") if craft_exit else "clean"
            if overridden:
                detail += f"; OVERRIDDEN: {override_reason.strip()}"
            if not allowed:
                detail = deck_to_pdf.refusal_message(craft_exit, failed, out)
                blocked = True
            steps[step] = {"exit": craft_exit, "detail": detail + "; " + frame_note}
        elif step == "geometry":
            rc, text = run_geometry(deck, chrome)
            steps[step] = {"exit": rc, "detail": text.splitlines()[-1] if text else ""}
        elif step == "render":
            steps[step] = _render_step(html, printed,
                                       png_dir or out.with_name(out.stem + "-png"), out.stem)
        elif step == "sync":
            steps[step] = _sync_step(html, against)
        elif blocked:
            steps[step] = {"exit": None, "detail": "not run: an earlier blocking step refused"}
        elif step == "pdf":
            try:
                rc = deck_to_pdf.print_pdf(deck, tmp_pdf, require_chrome(chrome))
            except ChromeNotFound as exc:
                rc, msg = 4, str(exc)
            else:
                msg = "printed" if rc == 0 else "Chrome produced no PDF"
            steps[step] = {"exit": rc, "detail": msg}
            blocked = rc != 0
        elif step == "pdf_check":
            try:
                problems = check_pdf_pages(html, tmp_pdf)
            except (FileNotFoundError, RuntimeError, ImportError) as exc:
                problems = [f"could not check the PDF: {exc}"]
            steps[step] = {"exit": 2 if problems else 0,
                           "detail": "; ".join(problems) or "pages, size, text all match"}
            if problems:
                blocked = True
                os.replace(tmp_pdf, rejected)
                printed = rejected
        elif step == "final":
            os.replace(tmp_pdf, out)
            printed = out
            detail = f"wrote {out}"
            if overridden:
                log = deck_to_pdf.log_override(out, deck, craft_exit, failed, override_reason)
                detail += f"; override logged to {log}"
            steps[step] = {"exit": 0, "detail": detail}

    tmp_pdf.unlink(missing_ok=True)
    if blocked:
        code = 2
    elif any(steps[s]["exit"] not in (0, None) for s in STEPS if s not in BLOCKING):
        code = 1
    else:
        code = 0
    return {"deck": str(deck), "out": str(out), "steps": steps, "exit": code,
            "overridden": overridden}


def _render_step(html: str, pdf: Path | None, target: Path, stem: str) -> dict:
    if pdf is None:
        return {"exit": None, "detail": "not run: no PDF was printed"}
    try:
        written = render_pdf_pages(pdf, target, stem)
    except (FileNotFoundError, RuntimeError, subprocess.SubprocessError) as exc:
        return {"exit": 1, "detail": f"could not rasterize {pdf.name}: {exc}"}
    n = render_slides.slide_count(html)
    rendered = min(len(written), n)
    return {"exit": 0 if rendered == n else 1, "detail": format_line(
        f"slides rendered to PNG from {pdf.name} in {target}", population=n,
        included=rendered, excluded={"not rendered": n - rendered})}


def _sync_step(html: str, against: list[Path]) -> dict:
    if not against:
        return {"exit": None, "detail": "no --against files given", "rows": []}
    result = deck_sync.compare(html, {str(p): p.read_text(encoding="utf-8") for p in against})
    rows = deck_sync.mismatches(result)
    return {"exit": 1 if rows else 0,
            "detail": deck_sync.summary_line(result) + " | same %(same)d, rounded "
                      "%(rounded)d, missing %(missing)d" % result["counts"],
            "rows": rows}


def report_markdown(result: dict) -> str:
    now = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    lines = [f"# Deck build run, {now}", "",
             f"- Deck: `{result['deck']}`", f"- Output: `{result['out']}`",
             f"- Overall exit: {result['exit']}", "",
             "| Step | Exit | Blocks | Detail |", "|---|---|---|---|"]
    for name in STEPS:
        s = result["steps"][name]
        detail = str(s["detail"]).replace("|", "\\|").replace("\n", " ")
        ex = "-" if s["exit"] is None else s["exit"]
        lines.append(f"| {name} | {ex} | {'yes' if name in BLOCKING else 'no'} | {detail} |")
    rows = result["steps"]["sync"].get("rows", [])
    lines += ["", "## Number mismatches (downstream file vs deck)", ""]
    if rows:
        lines += ["| File | Line | Number | State | Deck shows |", "|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {Path(r['file']).name} | {r['line']} | {r['raw']} | "
                         f"{r['state']} | {', '.join(r['deck']) or '-'} |")
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("deck")
    ap.add_argument("--out", required=True, help="the final PDF name, written directly")
    ap.add_argument("--against", action="append", default=[],
                    help="a downstream file to sync numbers against (repeatable)")
    ap.add_argument("--png-dir", default=None)
    ap.add_argument("--override-reason", default=None)
    ap.add_argument("--report", default=None, help="write the run report (markdown) here")
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--frame", default=None,
                    help="the frame.yaml craft's B11 and F15 read; default: the nearest "
                         "frame.yaml from the deck's folder up to output/<slug>/")
    a = ap.parse_args(argv)

    deck = Path(a.deck)
    against = [Path(p) for p in a.against]
    frame = Path(a.frame) if a.frame else None
    for p in [deck, *against, *([frame] if frame else [])]:
        if not p.is_file():
            print("cannot read " + str(p), file=sys.stderr)
            return 4
    if render_slides.slide_count(deck.read_text(encoding="utf-8")) == 0:
        print(f"no slide elements in {deck}", file=sys.stderr)
        return 4
    out = Path(a.out)
    if out.suffix.lower() != ".pdf":
        print(f"--out must name the final .pdf, got {out}", file=sys.stderr)
        return 4
    out.parent.mkdir(parents=True, exist_ok=True)

    result = build(deck, out, against, Path(a.png_dir) if a.png_dir else None,
                   a.override_reason, a.chrome, frame=frame)
    text = report_markdown(result)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    print(text)
    return result["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
