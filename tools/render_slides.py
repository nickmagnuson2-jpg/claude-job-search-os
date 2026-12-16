#!/usr/bin/env python3
"""Render each .slide in a deck HTML to its own PNG, one page per file.

PROMOTED from an engagement's scripts/ directory on 2026-09-21. It HARDCODED a path to
Google Chrome with no fallback; discovery now comes from tools/chrome_runner.py. What
stays here is policy: isolating one .slide per page, and writing the temp page BESIDE
the deck so asset-relative paths keep resolving.
"""


import argparse
import pathlib
import re
import shutil
import sys
import tempfile
from html.parser import HTMLParser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too (S2b, 2026-11-25)
from chrome_runner import ChromeNotFound, require_chrome, run as chrome_run

# Chrome discovery moved to tools/chrome_runner.py on promotion. This module used to
# HARDCODE /Applications/Google Chrome.app, which fails on any machine with Chromium
# instead -- and fails by producing no PNG rather than by saying why.
W, H = 1280, 720


# An opening tag of any element. A slide is the element whose class attribute carries the
# TOKEN "slide": a real deck used <section class="slide">, and its slide-head, slide-foot,
# slide-body and slide-counter children all start with the same five letters. The old
# pattern `class="slide[^"]*"` counted every slide-* child as a slide too, and isolate() only
# looked at <div>, so it marked none of them (S6, swarm 121426, org ruling on Owns).
_OPEN_TAG = re.compile(r"<([A-Za-z][\w-]*)(\s[^<>]*?)?/?>")
_CLASS_ATTR = re.compile(r"""\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def is_slide_tag(attrs: str) -> bool:
    """True when this tag's class attribute has "slide" as one of its tokens."""
    m = _CLASS_ATTR.search(attrs or "")
    if not m:
        return False
    return "slide" in (m.group(1) if m.group(1) is not None else m.group(2)).split()


def slide_tags(html: str) -> list[re.Match]:
    """Every opening tag that starts a slide, in document order."""
    return [m for m in _OPEN_TAG.finditer(html) if is_slide_tag(m.group(2))]


def slide_count(html: str) -> int:
    return len(slide_tags(html))


class _SlideText(HTMLParser):
    """Collect the text inside each slide element, script and style excluded.

    Superscripts are footnote marks, and two readers want them differently. A number
    reader (deck_sync) wants them DROPPED: "10 to 20<sup>1</sup>" is the band 20, not 201.
    A PDF text reader wants them GLUED to the text before them, because that is how
    pdftotext extracts them ("test1", "201").
    """

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
            "param", "source", "track", "wbr"}

    def __init__(self, sup: str = "drop"):
        super().__init__(convert_charrefs=True)
        if sup not in ("drop", "glue"):
            raise ValueError(f"sup must be 'drop' or 'glue', got {sup!r}")
        self.sup_mode = sup
        self.sup = 0
        self.depth = 0
        self.skip = 0
        self.slides: list[list[str]] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "sup":
            self.sup += 1
        if tag in self.VOID:
            return
        if self.depth:
            self.depth += 1
            return
        cls = dict(attrs).get("class") or ""
        if "slide" in cls.split():
            self.depth = 1
            self.slides.append([])

    def handle_startendtag(self, tag, attrs):
        pass  # a self-closed element (<path/>, <use/>) opens nothing

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag == "sup" and self.sup:
            self.sup -= 1
        if tag in self.VOID:
            return
        if self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth or self.skip:
            return
        parts = self.slides[-1]
        if self.sup:
            if self.sup_mode == "glue" and parts:
                parts[-1] += data
            elif self.sup_mode == "glue":
                parts.append(data)
            return
        parts.append(data)


def slide_texts(html: str, sup: str = "drop") -> list[str]:
    """The text of each slide, in order. `sup`: "drop" or "glue" superscripts (see above)."""
    p = _SlideText(sup)
    p.feed(html)
    p.close()
    return [" ".join(parts) for parts in p.slides]


def isolate(html: str, index: int) -> str:
    """Return the deck with only slide `index` (1-based) visible."""
    pieces, last = [], 0
    for n, m in enumerate(slide_tags(html), start=1):
        end = m.end() - (2 if m.group(0).endswith("/>") else 1)
        pieces.append(html[last:end] + f' data-page="{n}"')
        last = end
    marked = "".join(pieces) + html[last:]
    css = (
        "<style>html,body{margin:0;padding:0;background:#fff}"
        ".slide{margin:0 !important}"
        f'.slide:not([data-page="{index}"]){{display:none !important}}'
        "</style>"
    )
    return marked + css


def render(deck: pathlib.Path, out_dir: pathlib.Path, stem: str,
           chrome: str | None = None) -> list[pathlib.Path]:
    chrome = require_chrome(chrome)
    html = deck.read_text(encoding="utf-8")
    count = slide_count(html)
    if count == 0:
        sys.exit(f"no .slide blocks found in {deck}")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        # asset-relative paths keep working only if the temp file sits beside the deck
        for i in range(1, count + 1):
            page = deck.parent / f".render-p{i}.html"
            page.write_text(isolate(html, i), encoding="utf-8")
            shot = tmp / f"p{i}.png"
            proc = chrome_run(
                chrome,
                [
                    "--hide-scrollbars",
                    "--force-device-scale-factor=1",
                    "--default-background-color=FFFFFFFF",
                    f"--window-size={W},{H}",
                    "--virtual-time-budget=6000",
                    f"--screenshot={shot}",
                    page.as_uri(),
                ],
                timeout=120,
            )
            page.unlink()
            # check=True used to cover this. Chrome can exit 0 and write nothing, which
            # is the failure this repo names most often, so the ARTIFACT is the test.
            if proc.returncode != 0 or not shot.exists() or shot.stat().st_size == 0:
                raise RuntimeError(
                    f"Chrome produced no PNG for slide {i} (exit {proc.returncode}). "
                    f"{proc.stderr[-400:]}")
            dest = out_dir / f"{stem}-s{i}.png"
            shutil.copyfile(shot, dest)
            written.append(dest)
            print(f"  rendered page {i} -> {dest}")
    return written


def main(argv: list[str] | None = None) -> int:
    """Extracted from the __main__ block on promotion.

    Inline argparse under `if __name__` gives a tool no testable entry point: the CLI
    contract can only be exercised by spawning a subprocess, so in practice it is not
    exercised at all. The dispatch line below stays untestable by construction; every
    decision it makes now lives here.
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("deck")
    ap.add_argument("--out", default="slides")
    ap.add_argument("--stem", default="render")
    ap.add_argument("--chrome", default=None,
                    help="explicit browser path; checked, never trusted")
    a = ap.parse_args(argv)

    deck = pathlib.Path(a.deck)
    if not deck.exists():
        print("cannot read " + str(deck), file=sys.stderr)
        return 4
    try:
        render(deck.resolve(), pathlib.Path(a.out), a.stem, chrome=a.chrome)
    except ChromeNotFound as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
