#!/usr/bin/env python3
"""Run the mechanizable subset of Sections A-C of framework/deck-rubric.md against a rendered deck.

THE SIBLING OF check_frame_integrity.py, AND THE GAP IT CLOSES.

Section F had a checker from the day it was promoted. Sections A through E had none,
which is exactly how a deck built minutes after loading the mckinsey-slides skill
reached a rendered artifact with three C11 dash violations and zero C7 takeaway boxes
(measured 2026-09-17). This script is the missing half.

It does NOT score the whole rubric. Nine rules, chosen against one criterion, revised
after all three cross-model reviewers attacked the v1 design:

    EXCLUDE A RULE WHEN NOTHING HAS YET TESTED IT, NOT WHEN IT IS NEW.

v1 proposed excluding every rule authored 2026-09-17 on freshness grounds. Grok refuted
it: "authored today" is not "not taught by the prior engagement". A10 (provenance tier
per number) and E8 (the two-test cut pass) were both typed that day and both taught in
August, so a freshness filter would have dropped two of the best-evidenced rules in the
batch.

What actually keeps a rule out is checkability:
  * A10 needs semantics this script does not have. A weak detector on a good rule trains
    the gate to be ignored, which is worse than no gate.
  * E8 describes a PROCESS (how a cut pass is run), not a property of a rendered
    artifact. No artifact checker can see it.

THE THREE-STATE DESIGN, INHERITED DELIBERATELY FROM ITS SIBLING.

PASS, FAIL, CANNOT_RUN. A check that cannot execute -- the deck uses no lists, no
sticker is present, no chart title element is identifiable -- is NEVER reported as a
pass. Collapsing CANNOT_RUN into PASS produces a green result that means nothing and
reads like coverage.

A4 is the shape worth copying: PRESENCE of a sticker is a judgment call the script must
not make, POSITION is mechanical. So no sticker is CANNOT_RUN, and a misplaced sticker
is FAIL. Check what is mechanical, refuse the rest out loud.

CONVENTION COUPLING IS THE KNOWN LIMIT, AND IT IS REPORTED RATHER THAN HIDDEN.

The script finds a tracker, a source line, a sticker and a takeaway box by CSS class
convention (see CONVENTION below). A deck that names things differently gets
CANNOT_RUN on those rules, not a false pass. --convention-report prints what was
found so a mismatch is visible in one command.

Exit codes are the contract:
  0  no FAILs (there may be CANNOT_RUNs -- read fully_covered)
  2  at least one FAIL, or fewer than MIN_EXECUTED checks actually ran
  4  deck file unreadable, or no pages found

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/check_deck_craft.py <deck.html>
  ... --json
  ... --convention-report
  ... --bold-cap 10
  ... --frame output/<slug>/frame.yaml   # B11's register; default: frame.yaml beside the deck
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

# Em dash and en dash. A project hard rule bans the em dash in anything sent; it slipped
# through twice on 2026-09-17 and was caught by a human both times.
EM_DASH = "\u2014"
EN_DASH = "\u2013"

PASS = "PASS"
FAIL = "FAIL"
CANNOT_RUN = "CANNOT_RUN"

# A deck on which almost nothing executed has not been tested, however green it reads.
MIN_EXECUTED = 5

# Default cap for B7. "Bold only the first few words" -- a bold run longer than this
# stops being emphasis and becomes a second voice on the page.
DEFAULT_BOLD_CAP = 10

CONVENTION = {
    "slide": ("slide", "page"),
    "tracker": ("tracker", "sectiontracker", "section-tracker"),
    "sticker": ("sticker", "stamp", "status-flag"),
    "source": ("src", "source", "srcline"),
    "takeaway": ("take", "takeaway", "keytake", "key-takeaway"),
    "lede": ("lede", "lead", "action-title", "actiontitle"),
    "charttitle": ("charttitle", "chart-title", "chart-label"),
}

# C11. Only ever applied to STYLE surfaces, never to text nodes, which is what makes
# the "zero false positives" claim true: a slide may legitimately contain the word
# "dashed" in its prose and must not be flagged for it.
DASH_TOKENS = ("dashed", "dotted")
DASH_PROPS = ("border", "outline", "border-top", "border-right", "border-bottom",
              "border-left", "border-style", "outline-style", "text-decoration",
              "text-decoration-style", "column-rule", "column-rule-style")


class Result:
    """One rule's verdict. detail must always say WHY, including for CANNOT_RUN."""

    __slots__ = ("rule", "state", "detail", "offenders")

    def __init__(self, rule, state, detail, offenders=None):
        self.rule = rule
        self.state = state
        self.detail = detail
        self.offenders = offenders or []

    def as_dict(self):
        return {"rule": self.rule, "state": self.state,
                "detail": self.detail, "offenders": self.offenders}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text", "seq")

    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = attrs
        self.children = []
        self.parent = parent
        self.text = ""
        # Text runs and child nodes in document order. all_text() puts a node's own
        # text before ALL of its children, so "<li><b>$120K a year</b> ($10K a
        # month)</li>" reads "($10K a month) $120K a year": fine for a token count,
        # wrong for B12/C16/E11, which ask what LEADS and what sits in brackets.
        self.seq = []

    def ordered_text(self):
        out = []
        for part in self.seq:
            out.append(part if isinstance(part, str) else part.ordered_text())
        return re.sub(r"\s+", " ", " ".join(t for t in out if t)).strip()

    def classes(self):
        return (self.attrs.get("class") or "").lower().split()

    def style(self):
        return (self.attrs.get("style") or "").lower()

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def all_text(self):
        out = [self.text]
        for c in self.children:
            out.append(c.all_text())
        return " ".join(t for t in out if t)


# Void elements never take a close tag, so the naive stack would never pop them.
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}


class DeckParser(HTMLParser):
    """Minimal tolerant tree builder. Deliberately not bs4: no third-party dependency
    for a gate that has to run in any checkout."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.cur = self.root
        self.style_blocks = []
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        node = Node(tag.lower(), a, self.cur)
        self.cur.children.append(node)
        self.cur.seq.append(node)
        if tag.lower() == "style":
            self._in_style = True
        if tag.lower() not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        node = Node(tag.lower(), a, self.cur)
        self.cur.children.append(node)
        self.cur.seq.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "style":
            self._in_style = False
        if tag in VOID:
            return
        node = self.cur
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.cur = node.parent

    def handle_data(self, data):
        if self._in_style:
            self.style_blocks.append(data)
        elif data.strip():
            self.cur.text = (self.cur.text + " " + data.strip()).strip()
            self.cur.seq.append(data.strip())


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _is(node, kind):
    """True when node's class list matches a CONVENTION alias for kind."""
    want = CONVENTION[kind]
    return any(c in want for c in node.classes())


def _find(scope, kind):
    return [n for n in scope.walk() if _is(n, kind)]


def _is_logo(node, slide):
    """A logo is an svg whose own class, or an ancestor's class inside the page, names
    a logo, or whose <use> points at a logo symbol. Origin: a deck carried a logo svg on
    most pages, so A8 and C7 failed on pages with zero real charts on them."""
    n = node
    while n is not None and n is not slide:
        if any("logo" in c for c in n.classes()):
            return True
        n = n.parent
    return any(c.tag == "use" and "logo" in ((c.attrs.get("href") or "")
                                             + (c.attrs.get("xlink:href") or "")).lower()
               for c in node.walk())


def _charts(slide):
    """A chart is an <svg>, or an element the author marked as one. A bare <table>
    is NOT a chart: C7 is about charts, and C12 already says every page is a table.
    A logo svg is not a chart either (see _is_logo)."""
    return [n for n in slide.walk()
            if (n.tag == "svg" and not _is_logo(n, slide))
            or "chart" in " ".join(n.classes())]


def _tables(slide):
    return [n for n in slide.walk() if n.tag == "table"]


def _norm_num(tok):
    """Digit-normalise so $12,500 and 12500 and 12,500 all compare equal."""
    return re.sub(r"[^\d.]", "", tok).rstrip(".")


NUM_RE = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")


def _numbers(text):
    out = []
    for m in NUM_RE.finditer(text or ""):
        n = _norm_num(m.group(0))
        if n:
            out.append((m.group(0), n))
    return out


def _bold_runs(scope):
    """Every bold text run, as (text, word_count). <b>, <strong>, and inline
    font-weight >= 600 all count, because the page renders them identically."""
    runs = []
    for n in scope.walk():
        heavy = n.tag in ("b", "strong")
        if not heavy:
            m = re.search(r"font-weight\s*:\s*(\d{3}|bold)", n.style())
            if m:
                v = m.group(1)
                heavy = (v == "bold") or (v.isdigit() and int(v) >= 600)
        if heavy:
            t = n.all_text().strip()
            if t:
                runs.append((t, len(t.split())))
    return runs


def _dash_hits_in_declaration(decl):
    """Return the dash tokens found in a CSS declaration block, scoped to properties
    where a dash is actually a visual dash. Never scans text."""
    hits = []
    low = decl.lower()
    for prop in DASH_PROPS:
        for m in re.finditer(re.escape(prop) + r"\s*:\s*([^;{}]*)", low):
            val = m.group(1)
            for tok in DASH_TOKENS:
                if re.search(r"\b" + tok + r"\b", val):
                    hits.append(prop + ": " + val.strip())
    return hits


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------

def check_a2(slides):
    """Section tracker on every page. CANNOT_RUN when no page has one: the deck may
    use a convention this script does not know, and guessing would be a false pass."""
    have = [i for i, s in enumerate(slides, 1) if _find(s, "tracker")]
    if not have:
        return Result("A2", CANNOT_RUN,
                      "no element matching the tracker convention on any page, so the "
                      "deck's convention is unknown (looked for class in "
                      + str(CONVENTION["tracker"]) + ")")
    missing = [i for i, s in enumerate(slides, 1) if not _find(s, "tracker")]
    if missing:
        return Result("A2", FAIL,
                      "tracker on " + str(len(have)) + " of " + str(len(slides))
                      + " pages, so the convention exists and is applied inconsistently",
                      ["page " + str(i) + ": no tracker" for i in missing])
    return Result("A2", PASS, "tracker present on all " + str(len(slides)) + " pages")


def check_a4(slides):
    """Sticker in the house position: left, under the subtitle rule.

    PRESENCE is a judgment call this script must not make. POSITION is mechanical.
    The mechanical half is deliberately narrow: DOM order after the rule element, and
    no right-anchoring. It cannot compute true layout geometry and does not claim to."""
    stickers = [(i, n) for i, s in enumerate(slides, 1) for n in _find(s, "sticker")]
    if not stickers:
        return Result("A4", CANNOT_RUN,
                      "no sticker on any page. Whether one is NEEDED is a maturity "
                      "judgment (Preliminary / Draft / As of / HYPOTHESIS), which this "
                      "script refuses to make. Position is checked only when one exists")
    bad = []
    for i, n in stickers:
        st = n.style()
        if re.search(r"\bright\s*:", st) or "text-align:right" in st.replace(" ", ""):
            bad.append("page " + str(i)
                       + ": sticker is right-anchored; house position is left")
            continue
        slide = n
        while slide is not None and not _is(slide, "slide"):
            slide = slide.parent
        order = list(slide.walk()) if slide else []
        rules = [x for x in order if "rule" in x.classes()]
        if rules and order.index(n) < order.index(rules[0]):
            bad.append("page " + str(i)
                       + ": sticker precedes the subtitle rule in DOM order")
    if bad:
        return Result("A4", FAIL,
                      str(len(bad)) + " sticker(s) out of house position", bad)
    return Result("A4", PASS,
                  str(len(stickers))
                  + " sticker(s), all left-anchored and below the rule")


def check_a8(slides):
    """Every data page has a source. A cover page -- no chart, no table -- is exempt."""
    data_pages = [(i, s) for i, s in enumerate(slides, 1) if _charts(s) or _tables(s)]
    if not data_pages:
        return Result("A8", CANNOT_RUN,
                      "no page carries a chart or a table, so no page is a data page")
    if not any(_find(s, "source") for _, s in data_pages):
        return Result("A8", CANNOT_RUN,
                      "no element matching the source convention on any data page, so "
                      "the convention is unknown (looked for class in "
                      + str(CONVENTION["source"]) + ")")
    missing = ["page " + str(i) + ": data page with no source line"
               for i, s in data_pages if not _find(s, "source")]
    if missing:
        return Result("A8", FAIL,
                      str(len(missing)) + " of " + str(len(data_pages))
                      + " data pages have no source", missing)
    return Result("A8", PASS,
                  "source on all " + str(len(data_pages)) + " data pages")


def check_b4(slides):
    """A number in the title must be findable on the page.

    Digit-normalised, so $12,500 in the lede is satisfied by 12,500 in the body."""
    ledes = [(i, s, _find(s, "lede")) for i, s in enumerate(slides, 1)]
    if not any(l for _, _, l in ledes):
        return Result("B4", CANNOT_RUN,
                      "no element matching the lede convention on any page (looked for "
                      "class in " + str(CONVENTION["lede"]) + ")")
    offenders = []
    checked = 0
    for i, slide, lede_nodes in ledes:
        if not lede_nodes:
            continue
        lede_text = " ".join(n.all_text() for n in lede_nodes)
        title_nums = _numbers(lede_text)
        if not title_nums:
            continue
        excluded = set()
        for ln in lede_nodes:
            for sub in ln.walk():
                excluded.add(id(sub))
        body_nums = set()
        for n in slide.walk():
            if id(n) in excluded:
                continue
            body_nums.update(v for _, v in _numbers(n.text))
        for raw, norm in title_nums:
            checked += 1
            if norm not in body_nums:
                offenders.append("page " + str(i) + ": title carries " + raw
                                 + " and the body does not")
    if not checked:
        return Result("B4", CANNOT_RUN, "no page title carries a number")
    if offenders:
        return Result("B4", FAIL,
                      str(len(offenders)) + " of " + str(checked)
                      + " title number(s) not findable in the body", offenders)
    return Result("B4", PASS,
                  "all " + str(checked) + " title number(s) findable in the body")


def check_b5(slides):
    """Bullets: 2 to 5 per list. Never exactly one -- a list by definition has 2+."""
    lists = [(i, n) for i, s in enumerate(slides, 1) for n in s.walk()
             if n.tag in ("ul", "ol")]
    if not lists:
        return Result("B5", CANNOT_RUN,
                      "no <ul> or <ol> on any page, so there is no list to size")
    offenders = []
    for i, n in lists:
        items = [c for c in n.children if c.tag == "li"]
        if len(items) == 1:
            offenders.append("page " + str(i)
                             + ": list of exactly 1 item; a list has 2 or more")
        elif len(items) > 5:
            offenders.append("page " + str(i) + ": list of " + str(len(items))
                             + " items; the cap is 5")
        elif not items:
            offenders.append("page " + str(i) + ": list element with no items")
    if offenders:
        return Result("B5", FAIL,
                      str(len(offenders)) + " of " + str(len(lists))
                      + " lists out of range", offenders)
    return Result("B5", PASS,
                  "all " + str(len(lists)) + " lists carry 2 to 5 items")


def check_b7(slides, cap):
    """Bold only the first few words. Over-bolding distracts and lengthens."""
    runs = [(i, t, w) for i, s in enumerate(slides, 1) for t, w in _bold_runs(s)]
    if not runs:
        return Result("B7", CANNOT_RUN, "no bold runs found on any page")
    offenders = []
    for i, t, w in runs:
        if w > cap:
            snippet = t if len(t) <= 70 else t[:67] + "..."
            offenders.append("page " + str(i) + ": " + str(w) + "-word bold run (cap "
                             + str(cap) + '): "' + snippet + '"')
    if offenders:
        return Result("B7", FAIL,
                      str(len(offenders)) + " of " + str(len(runs))
                      + " bold runs exceed " + str(cap) + " words", offenders)
    return Result("B7", PASS,
                  "all " + str(len(runs)) + " bold runs are " + str(cap)
                  + " words or fewer")


def check_c2(slides):
    """Chart titles are two-part: bold subject, then italic unit after a comma.

    CANNOT_RUN when no chart title element is identifiable -- the title may be drawn
    inside the SVG, where this script cannot tell a title from an axis label."""
    titled = []
    for i, s in enumerate(slides, 1):
        for n in s.walk():
            if _is(n, "charttitle"):
                titled.append((i, n))
                continue
            # An <h3> is a chart title only when a chart sits in ITS OWN container.
            # Scoping to the whole page was a false positive on 2026-09-17: an <h3>
            # heading a prose column on a page that also held a chart was reported as
            # an untitled chart. A heading is only a chart's title if it is next to
            # the chart.
            if n.tag == "h3" and n.parent is not None and _charts(n.parent):
                titled.append((i, n))
    if not titled:
        return Result("C2", CANNOT_RUN,
                      "no chart title element identifiable. Titles set inside the SVG "
                      "are indistinguishable from axis labels to this script")
    offenders = []
    for i, n in titled:
        txt = n.all_text().strip()
        has_italic = any(c.tag in ("i", "em") or "italic" in c.style()
                         for c in n.walk())
        if "," not in txt:
            offenders.append("page " + str(i) + ': no comma, so no unit clause: "'
                             + txt[:60] + '"')
        elif not has_italic:
            offenders.append("page " + str(i)
                             + ': unit after the comma is not italic: "'
                             + txt[:60] + '"')
    if offenders:
        return Result("C2", FAIL,
                      str(len(offenders)) + " of " + str(len(titled))
                      + " chart titles are not two-part", offenders)
    return Result("C2", PASS,
                  "all " + str(len(titled)) + " chart titles are two-part")


def check_c7(slides):
    """Key takeaways box on any chart, and call out the number."""
    chart_pages = [(i, s) for i, s in enumerate(slides, 1) if _charts(s)]
    if not chart_pages:
        return Result("C7", CANNOT_RUN, "no page carries a chart")
    offenders = ["page " + str(i) + ": " + str(len(_charts(s)))
                 + " chart(s) and no key-takeaway element"
                 for i, s in chart_pages if not _find(s, "takeaway")]
    if offenders:
        return Result("C7", FAIL,
                      str(len(offenders)) + " of " + str(len(chart_pages))
                      + " chart pages have no takeaway box", offenders)
    return Result("C7", PASS,
                  "takeaway box on all " + str(len(chart_pages)) + " chart pages")


def check_c11(slides, style_blocks):
    """Do not use dashed elements.

    Scans STYLE SURFACES ONLY -- stroke-dasharray attributes, inline style
    declarations, and <style> blocks. Never text nodes, so prose containing the word
    "dashed" is not a false positive. This is what makes the rule fully deterministic."""
    offenders = []
    for i, s in enumerate(slides, 1):
        for n in s.walk():
            da = n.attrs.get("stroke-dasharray", "").strip().lower()
            if da and da not in ("none", "0"):
                offenders.append("page " + str(i) + ": <" + n.tag
                                 + '> stroke-dasharray="' + da + '"')
            for hit in _dash_hits_in_declaration(n.style()):
                offenders.append("page " + str(i) + ": <" + n.tag
                                 + "> inline style " + hit)
            m = re.search(r"stroke-dasharray\s*:\s*([^;]+)", n.style())
            if m and m.group(1).strip() not in ("none", "0"):
                offenders.append("page " + str(i) + ": <" + n.tag
                                 + "> inline stroke-dasharray: " + m.group(1).strip())
    for block in style_blocks:
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", block):
            sel, decl = rule.group(1).strip(), rule.group(2)
            for hit in _dash_hits_in_declaration(decl):
                offenders.append("stylesheet: " + sel + " { " + hit + " }")
            m = re.search(r"stroke-dasharray\s*:\s*([^;]+)", decl.lower())
            if m and m.group(1).strip() not in ("none", "0"):
                offenders.append("stylesheet: " + sel + " { stroke-dasharray: "
                                 + m.group(1).strip() + " }")
    if offenders:
        return Result("C11", FAIL,
                      str(len(offenders)) + " dashed or dotted element(s)", offenders)
    return Result("C11", PASS,
                  "no dashed or dotted strokes, borders or outlines on any style surface")


def check_r1(deck_path):
    """RENDER FRESHNESS. Did anyone actually LOOK at this page?

    THE ONLY MECHANICAL PROXY FOR THE RENDER-FIRST RULE, and it is a real one: a rendered
    image either exists and is newer than the source, or it does not. No judgment.

    Origin 2026-09-17: page copy passed four rounds of blind cross-model review while
    neither rendered direction had ever been looked at. On first render, five defects
    surfaced that no copy round had caught. A deck with no render newer than its source
    has not been seen by anybody, however green every other check reads."""
    html = Path(deck_path)
    try:
        html_mtime = html.stat().st_mtime
    except OSError:
        return Result("R1", CANNOT_RUN, "deck file not stat-able")
    siblings = [p for p in html.parent.rglob("*")
                if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".pdf") and p.is_file()]
    if not siblings:
        return Result("R1", FAIL,
                      "no rendered image or PDF anywhere beside this deck. Nobody has "
                      "looked at this page")
    newest = max(siblings, key=lambda p: p.stat().st_mtime)
    if newest.stat().st_mtime < html_mtime:
        age = (html_mtime - newest.stat().st_mtime) / 60.0
        return Result("R1", FAIL,
                      f"every render is older than the deck source, newest by {age:.0f} "
                      "minutes. The page has changed since anyone last saw it",
                      [f"newest render: {newest.name}"])
    return Result("R1", PASS, f"a render newer than the source exists ({newest.name})")


def check_d1(slides):
    """NO EM DASHES in anything sent. Scans TEXT only, never style surfaces.

    The mirror image of C11, which scans style surfaces and never text."""
    offenders = []
    for i, s in enumerate(slides, 1):
        for n in s.walk():
            for label, ch in (("em dash", EM_DASH), ("en dash", EN_DASH)):
                if ch in (n.text or ""):
                    snippet = " ".join(n.text.split())
                    if len(snippet) > 60:
                        snippet = snippet[:57] + "..."
                    offenders.append(f'page {i}: {label} in "{snippet}"')
    if offenders:
        return Result("D1", FAIL, f"{len(offenders)} dash(es) in sent text", offenders)
    return Result("D1", PASS, "no em or en dashes in any page text")


# "1,369 / 1,931 = 70.9%" -- an explicitly printed ratio the reader can check.
RATIO_RE = re.compile(
    r"(\d[\d,]*)\s*/\s*(\d[\d,]*)\s*=\s*(\d+(?:\.\d+)?)\s*%")


def check_c13(slides):
    """EVERY PRINTED RATIO RECOMPUTES FROM THE PRINTED VALUES.

    Only the explicit "a / b = c%" form, which is unambiguous and needs no semantics.
    The general C13 rule is wider and stays with the human; this catches the shape that
    a reader with a calculator would test first. Tolerance is half a unit in the last
    printed decimal place, so a correctly rounded figure passes and a wrong one does not."""
    checked, offenders = 0, []
    for i, s in enumerate(slides, 1):
        for n in s.walk():
            for m in RATIO_RE.finditer(n.text or ""):
                num = float(m.group(1).replace(",", ""))
                den = float(m.group(2).replace(",", ""))
                printed = m.group(3)
                if den == 0:
                    offenders.append(f"page {i}: division by zero in {m.group(0)!r}")
                    continue
                checked += 1
                decimals = len(printed.split(".")[1]) if "." in printed else 0
                tol = 0.5 * (10 ** -decimals)
                actual = num / den * 100.0
                if abs(actual - float(printed)) > tol:
                    offenders.append(
                        f"page {i}: {m.group(0)!r} but {num:,.0f}/{den:,.0f} "
                        f"= {actual:.{max(decimals,1)}f}%")
    if not checked and not offenders:
        return Result("C13", CANNOT_RUN,
                      "no ratio printed in the explicit 'a / b = c%' form. The wider C13 "
                      "rule still applies and is not checked here")
    if offenders:
        return Result("C13", FAIL,
                      f"{len(offenders)} printed ratio(s) do not recompute", offenders)
    return Result("C13", PASS,
                  f"all {checked} printed ratio(s) recompute from the printed values")


# --------------------------------------------------------------------------
# B11: the lede-claim register
# --------------------------------------------------------------------------
#
# WHY THIS RULE EXISTS. Every other check in this file is structural or numeric. B4
# confirms a title number is on the page and has no opinion about the word beside it.
# Five times a deck carried a correct figure inside a false sentence ("the worst hour"
# with the right percentage and the wrong superlative) and every gate was green.
#
# WHAT IS MECHANICAL AND WHAT IS NOT. Whether "worst" is TRUE needs the data and is not
# decidable here. Whether the author DECLARED what "worst" asserts, over which
# population, and which cell or check backs it, is decidable. So the rule forces the
# declaration and refuses the undeclared token. It does not verify the declaration.
#
# THE REGISTER LIVES IN frame.yaml (`lede_claims`), the governed record for a deck, not
# in a new file beside it.

CLAIM_TYPES = ("comparison", "superlative", "causal", "count", "attribution")
NOT_A_CLAIM = "not_a_claim"
BACKING_KINDS = ("cell", "check", "fact")
# The types that quantify over a population, and so must name it. "Worst hour" was true
# only among hours above a volume floor; the qualifier was dropped on the way to the page.
POPULATION_TYPES = ("comparison", "superlative", "count")

QUANTIFIER_WORDS = frozenset({
    "every", "all", "only", "never", "always", "none", "same",
    "everyone", "everything", "nobody", "nothing"})
RELATION_WORDS = frozenset({
    "replace", "replaces", "replaced", "replacing",
    "prove", "proves", "proved", "proven"})
COMPARATIVE_WORDS = frozenset({
    "more", "less", "fewer", "better", "worse", "faster", "slower", "higher", "lower",
    "larger", "smaller", "bigger", "greater", "cheaper", "longer", "shorter",
    "stronger", "weaker", "twice"})
SUPERLATIVE_WORDS = frozenset({"best", "worst", "most", "least", "fewest",
                               "maximum", "minimum", "dominant"})
# Verbs that compare without a comparative ending (added 2026-10-13: "Line A
# outperforms Line B" passed with no entry). Still a list: a comparison made with a
# word that is not here is not seen, and the PASS detail says so.
COMPARISON_VERBS = frozenset({
    "outperform", "outperforms", "outperformed", "outperforming",
    "underperform", "underperforms", "underperformed", "underperforming",
    "exceed", "exceeds", "exceeded", "exceeding",
    "surpass", "surpasses", "surpassed", "surpassing",
    "outpace", "outpaces", "outpaced", "outpacing",
    "dominate", "dominates", "dominated", "dominating"})
# Words of six or more letters ending in "est" that are not superlatives. The generic
# suffix rule exists so an unlisted superlative ("nearest", "busiest") is not a silent
# miss; this list is what keeps it from firing on nouns and verbs.
EST_NOT_SUPERLATIVE = frozenset({
    "interest", "request", "harvest", "forest", "invest", "reinvest", "divest",
    "suggest", "manifest", "contest", "protest", "honest", "dishonest", "modest",
    "immodest", "arrest", "digest", "ingest", "congest", "infest", "conquest",
    "inquest", "bequest", "behest", "earnest", "unrest", "attest", "detest", "molest",
    "retest", "pretest", "backtest", "playtest", "midwest", "northwest", "southwest",
    "tempest", "armrest", "headrest", "footrest", "everest"})
# An "-er" word directly before "than" is a comparative even when it is not in the list
# above ("pricier than"), except these two. Any word before "than" was tried first and
# flagged the noun in "300 more units than", double-counting a claim "more" already
# carries (measured on real decks, 2026-10-12).
THAN_NOT_COMPARATIVE = frozenset({"rather", "other"})
# A trigger word that is not a claim when this word precedes it.
PRECEDED_EXEMPT = {"least": ("at",), "most": ("at",), "longer": ("no",)}

_LEDE_WORD_RE = re.compile(r"\d+(?:\.\d+)?x\b|[a-z]+", re.IGNORECASE)
_MULTIPLIER_RE = re.compile(r"\d+(?:\.\d+)?x")
_QUOTE_RE = re.compile(r'"[^"]*"|“[^”]*”')


def _lede_tokens(text):
    """Trigger tokens in a lede, in order, as (token, start_offset). Lowercased."""
    words = [(m.group(0).lower(), m.start()) for m in _LEDE_WORD_RE.finditer(text or "")]
    out = []
    for k, (w, pos) in enumerate(words):
        prev = words[k - 1][0] if k else ""
        nxt = words[k + 1][0] if k + 1 < len(words) else ""
        if prev in PRECEDED_EXEMPT.get(w, ()):
            continue
        if (w in QUANTIFIER_WORDS or w in RELATION_WORDS or w in COMPARATIVE_WORDS
                or w in SUPERLATIVE_WORDS or w in COMPARISON_VERBS
                or _MULTIPLIER_RE.fullmatch(w)):
            out.append((w, pos))
        elif len(w) >= 6 and w.endswith("est") and w not in EST_NOT_SUPERLATIVE:
            out.append((w, pos))
        elif (nxt == "than" and len(w) >= 4 and w.endswith("er")
              and w not in THAN_NOT_COMPARATIVE):
            out.append((w, pos))
    return out


def _in_quotes(text, pos):
    return any(m.start() < pos < m.end() for m in _QUOTE_RE.finditer(text or ""))


def _norm_phrase(s):
    return " ".join(str(s).lower().split())


def _entry_errors(entry, facts):
    """Why a register entry is not a usable declaration. Empty list when it is."""
    if not isinstance(entry, dict):
        return ["is not a mapping"]
    errs = []
    for key in ("surface", "token"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            errs.append("has no `" + key + "`")
    ctype = entry.get("type")
    if ctype == NOT_A_CLAIM:
        if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
            errs.append("is `type: not_a_claim` with no `reason`")
        return errs
    if ctype not in CLAIM_TYPES:
        errs.append("has `type` " + repr(ctype) + ", which is not one of "
                    + ", ".join(CLAIM_TYPES + (NOT_A_CLAIM,)))
        return errs
    if not isinstance(entry.get("asserts"), str) or not entry["asserts"].strip():
        errs.append("has no `asserts` (what the sentence claims, in one line)")
    if ctype in POPULATION_TYPES and (
            not isinstance(entry.get("population"), str)
            or not entry["population"].strip()):
        errs.append("is a " + ctype + " with no `population` (what it quantifies over)")
    backing = entry.get("backing")
    if not isinstance(backing, dict):
        errs.append("has no `backing` mapping of {kind, ref}")
        return errs
    kind, ref = backing.get("kind"), backing.get("ref")
    if kind not in BACKING_KINDS:
        errs.append("has backing `kind` " + repr(kind) + ", which is not one of "
                    + ", ".join(BACKING_KINDS))
    if not isinstance(ref, str) or not ref.strip():
        errs.append("has an empty backing `ref`")
    elif kind == "fact" and ref.strip() not in (facts or {}):
        errs.append("names backing fact " + ref.strip()
                    + ", which is not in the frame's `facts`")
    return errs


def frame_context(deck_path, frame_arg=None):
    """Locate and load the frame whose `lede_claims` B11 reads.

    --frame wins; otherwise a frame.yaml beside the deck, so the rule does not depend
    on anyone remembering a flag. Returns {"frame", "origin", "problem"}; `problem` is
    a (state, detail) pair when no frame could be loaded. A frame that was explicitly
    named, or was found, and then fails to load is a FAIL: the register exists and
    cannot be read. No frame anywhere is CANNOT_RUN."""
    if frame_arg:
        path, origin = Path(frame_arg), "--frame " + str(frame_arg)
    else:
        path = Path(deck_path).parent / "frame.yaml"
        origin = "frame.yaml beside the deck"
        if not path.is_file():
            return {"frame": None, "origin": origin, "problem": (
                CANNOT_RUN, "no --frame supplied and no frame.yaml beside the deck, so "
                "there is no lede_claims register to read")}
    try:
        import yaml
    except ImportError:
        return {"frame": None, "origin": origin, "problem": (
            CANNOT_RUN, "PyYAML is not installed, so " + origin + " cannot be read")}
    try:
        frame = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return {"frame": None, "origin": origin, "problem": (
            FAIL, origin + " could not be loaded: " + " ".join(str(exc).split())[:160])}
    if not isinstance(frame, dict):
        return {"frame": None, "origin": origin, "problem": (
            FAIL, origin + " is not a mapping, so it holds no register")}
    return {"frame": frame, "origin": origin, "problem": None}


def check_b11(slides, frame_ctx):
    """Every comparative, superlative or quantifier in a lede has a registered claim.

    THREE STATES, AND WHICH IS WHICH.
      CANNOT_RUN  no frame; or a frame with no `lede_claims` key (this tool is shared,
                  and a deck whose frame predates the register is not failed for it; the
                  unchecked tokens are counted in the detail); or no lede element; or a
                  declared register and nothing to measure on either side.
      FAIL        a trigger token no entry covers; an entry that is untyped or unbacked;
                  an entry whose token its lede does not print; a register of the wrong
                  shape; a frame that exists and cannot be loaded.
      PASS        every trigger token is covered by a well-formed entry.

    `lede_claims: []` is a DECLARED register and fails an unbacked token. Absent says
    nothing; empty says "this deck makes no such claims".

    NOT EXEMPTED, ON PURPOSE: a token inside quotation marks, and a token inside a
    proper noun. Neither is separable from a real claim without semantics (scare quotes
    around the claim, a title-cased lede), so both are handled by DECLARATION: a
    quotation is `type: attribution` naming its source, a name is `type: not_a_claim`
    with a reason.

    WHAT A PASS DOES NOT MEAN. The trigger list is a lexicon, so a claim with no trigger
    word is not seen. And the author writes the register, so this forces a declaration,
    not a correct one. The PASS detail says both every time."""
    if frame_ctx is None:
        return Result("B11", CANNOT_RUN,
                      "no frame.yaml supplied, so there is no lede_claims register to read")
    if frame_ctx.get("problem"):
        state, detail = frame_ctx["problem"]
        return Result("B11", state, detail)
    frame, origin = frame_ctx["frame"], frame_ctx.get("origin") or "frame"

    ledes = {}
    for i, s in enumerate(slides, 1):
        nodes = _find(s, "lede")
        if nodes:
            ledes[i] = " ".join(n.all_text() for n in nodes)
    if not ledes:
        return Result("B11", CANNOT_RUN,
                      "no element matching the lede convention on any page (looked for "
                      "class in " + str(CONVENTION["lede"]) + ")")
    found = {i: _lede_tokens(t) for i, t in ledes.items()}
    n_tokens = sum(len(v) for v in found.values())
    n_ledes = sum(1 for v in found.values() if v)

    register = frame.get("lede_claims")
    if register is None:
        return Result("B11", CANNOT_RUN,
                      origin + " declares no `lede_claims` register. " + str(n_tokens)
                      + " trigger token(s) in " + str(n_ledes) + " of " + str(len(ledes))
                      + " lede(s) went unchecked")
    if not isinstance(register, list):
        return Result("B11", FAIL,
                      "`lede_claims` in " + origin + " must be a list of entries, got "
                      + type(register).__name__)
    if not n_tokens and not register:
        return Result("B11", CANNOT_RUN,
                      "no trigger token in any of " + str(len(ledes)) + " lede(s) and "
                      "no register entry, so nothing was measured. A claim with no "
                      "trigger word is not seen by this rule")

    facts = frame.get("facts") if isinstance(frame.get("facts"), dict) else {}
    offenders = []
    usable = {}  # page -> [[phrase, used]]
    n_claims = n_not_claims = 0
    for k, entry in enumerate(register, 1):
        errs = _entry_errors(entry, facts)
        label = "lede_claims[" + str(k) + "]"
        if isinstance(entry, dict) and isinstance(entry.get("token"), str):
            label += ' "' + entry["token"].strip() + '"'
        if errs:
            offenders += [label + " " + e for e in errs]
            continue
        surface = entry["surface"].strip()
        m = re.fullmatch(r"slide-(\d+)", surface)
        page = int(m.group(1)) if m else None
        if page not in ledes:
            offenders.append(label + " names surface " + surface + ", which is not a "
                             "page with a lede in this deck (pages are slide-1 to slide-"
                             + str(len(slides)) + ")")
            continue
        phrase = _norm_phrase(entry["token"])
        if not re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])",
                         _norm_phrase(ledes[page])):
            offenders.append(label + " is registered on " + surface + ", whose lede "
                             "does not print it. The register describes a sentence the "
                             "page no longer carries")
            continue
        usable.setdefault(page, []).append([phrase, False])
        if entry["type"] == NOT_A_CLAIM:
            n_not_claims += 1
        else:
            n_claims += 1

    for page in sorted(found):
        for tok, pos in found[page]:
            for slot in usable.get(page, []):
                if not slot[1] and (tok == slot[0] or tok in slot[0].split()):
                    slot[1] = True
                    break
            else:
                msg = ("page " + str(page) + ': "' + tok + '" in the lede has no '
                       "registered claim on slide-" + str(page))
                if _in_quotes(ledes[page], pos):
                    msg += (". It sits inside a quotation: register it as `type: "
                            "attribution` and name the source as its backing")
                else:
                    msg += (". Register what it asserts and what backs it, or, if it "
                            "is part of a name, `type: not_a_claim` with a reason")
                offenders.append(msg)

    if offenders:
        return Result("B11", FAIL,
                      str(len(offenders)) + " defect(s) across " + str(n_tokens)
                      + " trigger token(s) and " + str(len(register))
                      + " register entr" + ("y" if len(register) == 1 else "ies")
                      + " (" + origin + ")", offenders)
    return Result("B11", PASS,
                  "all " + str(n_tokens) + " trigger token(s) in " + str(n_ledes)
                  + " lede(s) are covered: " + str(n_claims) + " typed and backed, "
                  + str(n_not_claims) + " declared not a claim (" + origin + "). "
                  "Backing is declared, not verified, and a claim with no trigger word "
                  "is not seen")


def check_f15(deck_path, frame_ctx):
    """F15 from check_frame_integrity.py, run here because this gate holds the deck.

    Every distinctive number a page prints must be carried by a fact that some element
    declaring that page cites. The rule lives in check_frame_integrity.check_F15; that
    gate is run without a deck, so on its own F15 reported CANNOT_RUN on every real
    build and a figure printed on slide 1 with no declaring element shipped green
    (2026-09-21). No loadable frame is CANNOT_RUN: an unloadable one is B11's FAIL."""
    if not frame_ctx or frame_ctx.get("problem"):
        detail = (frame_ctx or {}).get("problem", (None, "no frame.yaml supplied"))[1]
        return Result("F15", CANNOT_RUN, detail + "; F15 has no element register to read")
    from check_frame_integrity import check_F15  # needs PyYAML, present once a frame loaded
    r = check_F15(frame_ctx["frame"], deck_path)
    return Result("F15", r.state, r.detail, r.offenders)


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# B12, B13, C16, E11: reader defects a person caught on a real deck (added 2026-12-14)
#
# Each one was caught by a person after automated review passed (the like-for-like
# audit in the analysis-method workstream).
# Every phrase list and threshold below lives HERE ONCE; framework/deck-rubric.md
# cites the rule id and never copies a list.
# --------------------------------------------------------------------------

def _ledes(slide):
    """The page's lede text, in document order. Nested lede elements count once."""
    out = []
    for n in _find(slide, "lede"):
        anc, nested = n.parent, False
        while anc is not None and anc is not slide:
            if _is(anc, "lede"):
                nested = True
                break
            anc = anc.parent
        if not nested:
            t = n.ordered_text()
            if t:
                out.append(t)
    return out


def _page_text(slide):
    return slide.ordered_text()


# B12. A title is a claim: a subject and a verb stating a finding (A1; no ending
# punctuation needed). Detection is a CLOSED verb list plus its regular forms, never
# a suffix rule: "accounts", "checks" and "costs" are nouns on most pages, and a
# suffix rule would pass every noun-phrase title that ends in a plural. The list can
# miss a verb (a false FAIL, seen at once on the page and fixed by adding the verb
# here); it cannot invent one.
_VERB_BASES = """
add affect allow apply arrive ask beat become begin book bring build buy call carry cause
diagnose rank
change choose clear close collect come compare cost cover create cut decide decline
depend deliver double drive drop earn end exceed expand explain fail fall find finish
fix follow gain get give go grow halve happen have help hold improve increase keep
know land lead lift lose lower make matter mean meet miss move need offer open
outperform outpace overtake own pass pay pick plan price produce prove pull push
put raise reach read recover reduce remain replace require rest return rise run save
say scale see sell send set shift show shrink sit slow solve spend split stall start
stay stop suggest take test tie track trail trigger turn use vary want win work write
""".split()
_IRREGULAR = """
is are was were be been being am will would can could should must may might shall
has had does did done isn't aren't wasn't weren't won't can't doesn't didn't
began begun bought brought built came chose chosen cut drove driven fell fallen
found gave given got gone grew grown held kept knew known led lost made meant met
paid put ran rose risen said saw seen sold sent set shrank sat spent split stood
took taken wrote written won
""".split()


def _verb_forms():
    forms = set(_IRREGULAR)
    for b in _VERB_BASES:
        forms.add(b)
        if b.endswith("y") and b[-2:-1] not in "aeiou":
            forms.update({b[:-1] + "ies", b[:-1] + "ied"})
        elif b.endswith(("s", "sh", "ch", "x", "z", "o")):
            forms.update({b + "es", b + "ed"})
        else:
            forms.add(b + "s")
            forms.add(b + "d" if b.endswith("e") else b + "ed")
        if b.endswith("e"):
            forms.add(b[:-1] + "ing")
        else:
            forms.add(b + "ing")
    return frozenset(forms)


VERB_FORMS = _verb_forms()
# A finding needs a finite verb. An -ing form alone ("Raising uptime on Line C") is a
# topic, so it does not count; a base that ends in -ing ("bring") still does.
FINITE_VERBS = frozenset(w for w in VERB_FORMS
                         if not w.endswith("ing") or w in _VERB_BASES) - {"being"}
# A title that opens on one of these is a yes/no question ("Should the plant add a
# shift"), not a finding.
QUESTION_OPENERS = frozenset("""is are was were do does did can could should will would
has have had may might must shall""".split())
# A title that only names a section is a divider, not a page that owes a claim.
DIVIDER_TITLES = frozenset({"appendix", "backup", "agenda", "contents", "questions",
                            "thank you", "q&a", "next steps", "annex"})
# A title that opens on one of these asks a question or names a topic ("What happens
# if the supplier slips", "How fast the line can grow"); it states no finding.
TOPIC_OPENERS = frozenset({"what", "why", "how", "which", "who", "where", "when",
                           "whether"})
_WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")
_COPULA = frozenset({"is", "are", "was", "were"})
_SUBORDINATORS = frozenset({"if", "when", "whether", "unless", "once"})


def _pseudo_cleft(words):
    """'What the line needs is X' is a claim; 'What happens if X slips' is a
    topic. The claim has a copula in its main clause, after the wh-word's own clause
    starts and before any subordinate clause ('if', 'when') opens; a copula straight
    after the wh-word ('What is the plan') is a question."""
    for w in words[2:]:
        if w in _SUBORDINATORS:
            return False
        if w in _COPULA:
            return True
    return False


def check_b12(slides):
    """Each lede is a claim: a subject, then a finite verb; it does not open on a
    question word. The first word is the subject's place, so a verb there with no
    verb after it is a label ("Plan for the next quarter"), not a finding. A word
    that is both noun and verb later in the title ("shift") still counts as a verb:
    the list can miss a label, it cannot invent one."""
    seen, bad = 0, []
    for i, s in enumerate(slides, 1):
        for lede in _ledes(s):
            if lede.strip().lower() in DIVIDER_TITLES:
                continue
            seen += 1
            words = _WORD_RE.findall(lede.lower())
            if words and words[0] in TOPIC_OPENERS and not _pseudo_cleft(words):
                bad.append("page " + str(i) + ": opens on '" + words[0]
                           + "', a topic, not a finding: " + lede)
            elif words and words[0] in QUESTION_OPENERS:
                bad.append("page " + str(i) + ": opens on '" + words[0]
                           + "', a question, not a finding: " + lede)
            elif not any(w in FINITE_VERBS for w in words[1:]):
                bad.append("page " + str(i) + ": no verb, a label, not a claim: " + lede)
    if not seen:
        return Result("B12", CANNOT_RUN, "no lede on any page (looked for class in "
                      + str(CONVENTION["lede"]) + "), so no title could be read")
    if bad:
        return Result("B12", FAIL, str(len(bad)) + " of " + str(seen)
                      + " titles state no finding", bad)
    return Result("B12", PASS, "all " + str(seen) + " titles carry a verb and a finding")


# B13. Phrases that mark machine-written text. A person reads them as filler and
# discounts the page. Matched on whole words, case-insensitive, over the rendered
# text of every page. Rows the owner has banned on writes (tools/check_banned_phrase.py
# tables, rubric E10) are read from THAT module's loaders, never copied here.
AI_TELL_PHRASES = (
    "delve", "delves", "it's worth noting", "it is worth noting", "worth noting that",
    "in today's", "ever-evolving", "ever-changing", "fast-paced world", "tapestry",
    "testament to", "seamless", "seamlessly", "game-changer", "game changer",
    "unlock", "unlocks", "unlocking", "unleash", "supercharge", "holistic",
    "synergy", "synergies", "paradigm", "cutting-edge", "best-in-class",
    # Not "robust": "the estimate is robust to the discount rate" is the
    # sensitivity-analysis sense, and decks use it that way.
    "world-class", "leverage", "leverages", "leveraging", "empower",
    "empowers", "elevate", "elevates", "streamline", "streamlines", "transformative",
    "pivotal", "crucial", "navigate the", "navigating the", "landscape",
    "deep dive", "at the end of the day", "move the needle", "moving the needle",
    "furthermore", "moreover", "in conclusion",
    "in summary", "key insight", "actionable insights", "harness", "harnessing",
)
# The contrast frame counts only in its full form: "we do not only sell parts"
# and "fixes, not just finds" are plain English; "not only X, but Y" is the tell.
AI_TELL_FRAMES = (r"not (?:only|just)\b[^.;:]{1,80}?,?\s+but\b",)
_AI_TELL_RES = tuple((p, re.compile(r"(?<![\w-])" + re.escape(p) + r"(?![\w-])",
                                    re.IGNORECASE)) for p in AI_TELL_PHRASES) + tuple(
    (f, re.compile(r"(?<![\w-])" + f, re.IGNORECASE)) for f in AI_TELL_FRAMES)


def _banned_rows():
    """Rows from the banned-phrase tables, through that hook's own loaders. A missing
    or malformed table is reported, never treated as 'no rows'."""
    try:
        import check_banned_phrase as cbp
    except Exception as e:  # the hook module is optional to this gate
        return [], "banned-phrase tables not loaded (" + e.__class__.__name__ + ")"
    rows, notes = [], []
    for name, loader in (("shipped", lambda: cbp.load_table(cbp.TABLE_PATH,
                                                             allow_empty=True)),
                         ("private", cbp.load_private_table),
                         ("user", cbp.load_user_table)):
        try:
            rows.extend((pat, name) for pat, *_ in loader())
        except Exception as e:
            notes.append(name + " table unreadable (" + e.__class__.__name__ + ")")
    return rows, "; ".join(notes)


def check_b13(slides, banned_rows=None):
    if banned_rows is None:
        banned_rows, note = _banned_rows()
    else:
        note = ""
    hits = []
    for i, s in enumerate(slides, 1):
        text = _page_text(s)
        for phrase, rx in _AI_TELL_RES:
            for m in rx.finditer(text):
                hits.append("page " + str(i) + ": '" + m.group(0) + "' (AI-tell list)")
        for pat, table in banned_rows:
            for m in pat.finditer(text):
                hits.append("page " + str(i) + ": '" + m.group(0) + "' (" + table
                            + " banned-phrase table)")
    tail = (" [" + note + "]") if note else ""
    if hits:
        return Result("B13", FAIL, str(len(hits)) + " machine-writing phrase(s) in the "
                      "rendered text" + tail, hits)
    return Result("B13", PASS, "no AI-tell or banned phrase on " + str(len(slides))
                  + " pages (" + str(len(AI_TELL_PHRASES)) + " list phrases, "
                  + str(len(banned_rows)) + " table rows)" + tail)


# C16. Like for like: two numbers a reader compares share their basis. Four axes are
# mechanical; the denominator and volume-basis axes need to know WHAT a number
# counts, so they are delegated (listed under needs_semantics), not guessed.
#   time      one time unit leads; the other may follow only in brackets
#   rounding  one value per quantity: two integers >= ROUNDING_MIN within
#             ROUNDING_TOL of each other are one quantity printed two ways
#   threshold thresholds sit in one unit: a rate threshold and a money-per-unit
#             threshold in one deck make the reader compare across units
#   average   a non-integer count ("2.5 visits") says it is an average
ROUNDING_MIN = 100
ROUNDING_TOL = 0.005
_TIME_UNITS = {"month": "month", "mo": "month", "year": "year", "yr": "year",
               "week": "week", "wk": "week", "quarter": "quarter", "day": "day",
               "monthly": "month", "yearly": "year", "annually": "year",
               "weekly": "week", "quarterly": "quarter", "daily": "day"}
# One definition of "per unit of time" for dollars and counts: "a month", "per yr",
# "/mo", or the adverb "monthly". The unit word is the last group of each pattern.
_UNIT_WORDS = "month|mo|year|yr|week|wk|quarter|day"
_UNIT_ADVERBS = "monthly|yearly|annually|weekly|quarterly|daily"
_PER_TIME = (r"(?:\s*(?:,\s*)?(?:a|an|per|each|/)\s*(?=(?:" + _UNIT_WORDS + r")\b)"
             r"|\s+(?=(?:" + _UNIT_ADVERBS + r")\b))"
             r"(" + _UNIT_WORDS + "|" + _UNIT_ADVERBS + r")\b")
_MONEY = r"\$\d[\d,]*(?:\.\d+)?\s?[KMB]?"
_MONEY_TIME_RE = re.compile(
    r"(" + _MONEY + r"(?:\s*(?:to|-|–)\s*\$?\d[\d,]*(?:\.\d+)?\s?[KMB]?)?|\$[KMB]\b)"
    + _PER_TIME, re.IGNORECASE)
# Not after a letter: "L867" and "v6" are references and versions, not quantities.
_INT_RE = re.compile(
    r"(?<![\$\d.,A-Za-z])(\d{1,3}(?:,\d{3})+|\d{3,})(?![\d.,]*\d)(?!\s?[%KMBkx])")
_YEAR_RE = re.compile(r"^(19|20)\d\d$")
_THRESH_RE = re.compile(
    r"\b(?:pass(?:es)?|exceeds?|above|below|under|over|more than|less than|at least|"
    r"at most|falls? below|rises? above|switch(?:es)?\b[^.;]{0,30}?\b(?:if|when|once))"
    # The article is lowercase only: "under C 9" names Option C, it is not "under a 9".
    r"\s+(?-i:an?\s+|the\s+)?(?:average\s+of\s+)?"
    r"(\$?\d[\d,]*(?:\.\d+)?%?(?:\s?[KMB]\b)?(?:\s+(?:per|an?|each)\s+[a-z]+)?)",
    re.IGNORECASE)
_AVG_WORDS = ("average", "avg", "mean", "median", "typical")
# Words after a decimal that are a measure or a unit, not a count of things.
_NOT_COUNT = frozenset("""points pts pp percent percentage times x years months weeks
days hours minutes seconds mins secs hrs miles km kg lbs stars degrees ratio
across plus versus was is has does this its as us thus less unless yes his always
perhaps besides towards whereas""".split())
_DEC_COUNT_RE = re.compile(
    r"(?<![\$\d.,A-Za-z−-])(\d+\.\d+)\s+(?:(?:per|an?|each)\s+([a-z]+)|([a-z]+s))\b",
    re.IGNORECASE)


def _bracketed(text, pos):
    return text.count("(", 0, pos) > text.count(")", 0, pos)


# A count over time: "1,340 crates a month", "310 crates per week". The noun keys the
# comparison: crates a month are compared with crates a year, never with shifts a day.
# A noun that is itself a span of time ("5 days a week") is a schedule, not a quantity.
# A modifier before the noun ("1,340 more crates a month") is skipped: the key is crates.
_COUNT_TIME_RE = re.compile(
    r"(?<![\$\d.,A-Za-z])(\d[\d,]*(?:\.\d+)?\s?[KMB]?)\s+([a-z]+)(?:\s+([a-z]+))?"
    + _PER_TIME, re.IGNORECASE)
_SPAN_NOUNS = frozenset("""day days week weeks month months year years quarter quarters
hour hours minute minutes hr hrs min mins time times a an per each""".split())
_COUNT_MODIFIERS = frozenset(
    "more fewer new extra additional other total net gross".split())


def _odd_units(lead, want=None):
    if want:
        return [o + " leads in " + u + "s; the brief's unit is " + want
                for u, offs in sorted(lead.items()) if u != want for o in offs]
    if len(lead) < 2:
        return []
    main = max(sorted(lead), key=lambda u: len(lead[u]))
    return [o + " leads in " + u + "s while " + str(len(lead[main])) + " figures lead in "
            + main + "s" for u, offs in sorted(lead.items()) if u != main for o in offs]


def _time_axis(pages, time_unit=None):
    lead, counts = {}, {}
    for i, text in pages:
        for m in _MONEY_TIME_RE.finditer(text):
            if _bracketed(text, m.start()):
                continue
            u = _TIME_UNITS[m.group(2).lower()]
            lead.setdefault(u, []).append("page " + str(i) + ": " + m.group(0))
        for m in _COUNT_TIME_RE.finditer(text):
            noun = m.group(2).lower()
            if noun in _COUNT_MODIFIERS and m.group(3):
                noun = m.group(3).lower()
            if noun in _SPAN_NOUNS or _bracketed(text, m.start()):
                continue
            u = _TIME_UNITS[m.group(4).lower()]
            counts.setdefault(_stem(noun), {}).setdefault(u, []).append(
                "page " + str(i) + ": " + m.group(0))
    want = _TIME_UNITS.get(time_unit.lower(), time_unit.lower()) if time_unit else None
    # The brief's unit governs the dollar answers; counts need only agree with each other.
    return _odd_units(lead, want) + [o for _, c in sorted(counts.items())
                                     for o in _odd_units(c)]


_SCALE = {"": 1, "K": 10 ** 3, "M": 10 ** 6, "B": 10 ** 9}
# A dollar value, scaled: "$1,340", "$52.1K", "$52.1k", "$1.5M", "$1.5m". Counts and
# dollars are kept apart, so "$1,340" never meets "1,341 crates".
_MONEY_VAL_RE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?:\s?([KMBkm])\b)?")
# A scaled count, "830K crates": capitals only, since a bare "5m" is a length.
_SCALED_COUNT_RE = re.compile(r"(?<![\$\d.,A-Za-z])(\d[\d,]*(?:\.\d+)?)\s?([KMB])\b")


def _near(where, label):
    vals = sorted(where)
    out = []
    for a, b in zip(vals, vals[1:]):
        if (b - a) / b <= ROUNDING_TOL:
            out.append(label(a) + " (pages " + ", ".join(map(str, sorted(where[a])))
                       + ") and " + label(b) + " (pages "
                       + ", ".join(map(str, sorted(where[b])))
                       + "): one quantity printed two ways?")
    return out


def _rounding_axis(pages):
    where, money = {}, {}
    for i, text in pages:
        for m in _INT_RE.finditer(text):
            raw = m.group(1)
            if "," not in raw and _YEAR_RE.match(raw):
                continue
            v = int(raw.replace(",", ""))
            if v >= ROUNDING_MIN:
                where.setdefault(v, set()).add(i)
        for m in _SCALED_COUNT_RE.finditer(text):
            if text[:m.start()].rstrip().endswith("$"):
                continue
            v = round(float(m.group(1).replace(",", "")) * _SCALE[m.group(2)])
            if v >= ROUNDING_MIN:
                where.setdefault(v, set()).add(i)
        for m in _MONEY_VAL_RE.finditer(text):
            v = round(float(m.group(1).replace(",", ""))
                      * _SCALE[(m.group(2) or "").upper()], 2)
            if v >= ROUNDING_MIN:
                money.setdefault(v, set()).add(i)
    return (_near(where, str)
            + _near(money, lambda v: "$" + format(v, ",.2f").rstrip("0").rstrip(".")))


def _threshold_kind(val):
    v = val.lower()
    if "%" in v:
        return "rate"
    if "$" in v:
        return "money per unit" if re.search(r"\s(per|an?|each)\s", v) else "money"
    return "count"


def _threshold_axis(pages):
    kinds = {}
    for i, text in pages:
        for m in _THRESH_RE.finditer(text):
            k = _threshold_kind(m.group(1))
            kinds.setdefault(k, []).append("page " + str(i) + ": "
                                           + m.group(0).strip())
    if "rate" in kinds and "money per unit" in kinds:
        return [o + " (money per unit) beside " + str(len(kinds["rate"]))
                + " rate threshold(s), e.g. " + kinds["rate"][0]
                for o in kinds["money per unit"]]
    return []


def _average_axis(pages):
    out = []
    for i, text in pages:
        for m in _DEC_COUNT_RE.finditer(text):
            noun = (m.group(2) or m.group(3) or "").lower()
            if noun in _NOT_COUNT or text[:m.start()].rstrip().endswith("$"):
                continue
            window = text[max(0, m.start() - 60):m.end() + 20].lower()
            if not any(w in window for w in _AVG_WORDS):
                out.append("page " + str(i) + ": '" + m.group(0)
                           + "' is a non-integer count with no 'average'")
    return out


def check_c16(slides, time_unit=None):
    pages = [(i, _page_text(s)) for i, s in enumerate(slides, 1)]
    if not any(_NUMBER_ANY.search(t) for _, t in pages):
        return Result("C16", CANNOT_RUN, "no number printed on any page")
    axes = (("time", _time_axis(pages, time_unit)), ("rounding", _rounding_axis(pages)),
            ("threshold", _threshold_axis(pages)), ("average", _average_axis(pages)))
    bad = [name + ": " + o for name, offs in axes for o in offs]
    if bad:
        return Result("C16", FAIL, "numbers set side by side on different bases ("
                      + ", ".join(n + " " + str(len(o)) for n, o in axes if o) + ")", bad)
    return Result("C16", PASS, "time, rounding, threshold and average axes consistent"
                  + (" (brief unit: " + time_unit + ")" if time_unit else "")
                  + "; denominator and volume basis need semantics, not checked")


_NUMBER_ANY = re.compile(r"\d")

# E11. The titles alone answer the brief. Mechanical half of E1: every brief question
# shares at least E11_MIN_SHARED content words with some title, and at least one title
# carries a dollar figure (in the brief's time unit when one is given). Whether the
# titles TELL THE STORY is judgment: reader_review.py --titles-only.
# One shared stemmed word. Two refused a title that answered its question while
# sharing only one word with it. This half
# is coarse by design; whether a title ANSWERS is the --titles-only read's job.
E11_MIN_SHARED = 1
_SHORT_STOP = frozenset("""the and for are was its who why how one per but not
you all any can did has had may our out own see too use she him her his""".split())
# A brief question that asks for money: then some title must carry a dollar figure.
_MONEY_ASK = re.compile(r"\$|\bdollars?\b|\bhow much\b|\bworth\b|\bvalue\b|\bcosts?\b|"
                        r"\brevenue\b|\bsavings?\b|\bprofit\b|\bmoney\b", re.IGNORECASE)
_STOP = frozenset("""about above after again against also because been before being
below between both could does doing down during each from further have having here
into itself just more most other over same should some such than that their them
then there these they this those through under until very what when where which
while will with would your""".split())


def _stem(w):
    """Crude, symmetric stem: 'molds'/'mold' and 'labeling'/'label' meet. A real run
    failed E11 on a deck because a plural never met its singular."""
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[:-len(suf)]
            break
    return w[:-1] if w.endswith("e") and len(w) > 3 else w


def _content_words(text):
    # 3 letters and up: "fix" and "pay" carry the question.
    return {_stem(w) for w in _WORD_RE.findall(text.lower())
            if len(w) >= 3 and w not in _STOP and w not in _SHORT_STOP}


# A dollar figure LEADS a title when it sits in the title's first clause: before any
# comma, semicolon or dash. "Line C is worth $9K a month, from a second shift" leads;
# "Line C should run a second shift, worth $9K a month" trails. A thousands comma
# ("1,340") is not a break.
_CLAUSE_BREAK = re.compile(r",(?!\d)|;|\s[–—-]\s")


def _in_first_clause(title, pos):
    br = _CLAUSE_BREAK.search(title)
    return br is None or pos < br.start()


def check_e11(slides, brief_questions=None, time_unit=None):
    titles = [(i, t) for i, s in enumerate(slides, 1) for t in _ledes(s)]
    if not brief_questions:
        return Result("E11", CANNOT_RUN, "no brief questions given (--brief FILE, one "
                      "question per line), so 'do the titles answer the brief' has no "
                      "question to test against")
    if not titles:
        return Result("E11", CANNOT_RUN, "no lede on any page")
    bad = []
    for q in brief_questions:
        want = _content_words(q)
        best = max((len(want & _content_words(t)), i) for i, t in titles)
        if best[0] < min(E11_MIN_SHARED, len(want)):
            bad.append("no title answers: " + q)
    money_asked = any(_MONEY_ASK.search(q) for q in brief_questions)
    money = [(i, t) for i, t in titles if re.search(r"\$\d", t)]
    unit_unknown = False
    if money_asked and not money:
        bad.append("the brief asks for money and no title carries a dollar figure")
    elif money_asked and not time_unit:
        unit_unknown = True
    elif money_asked:
        want = _TIME_UNITS.get(time_unit.lower(), time_unit.lower())
        ok = [(i, t) for i, t in money
              if any(_TIME_UNITS[m.group(2).lower()] == want and not _bracketed(t, m.start())
                     and _in_first_clause(t, m.start())
                     for m in _MONEY_TIME_RE.finditer(t))]
        if not ok:
            bad.append("no title leads with a dollar figure " + "a " + want
                       + " (the brief's unit) in its first clause; titles with dollars: "
                       + "; ".join("page " + str(i) + ": " + t for i, t in money))
    if bad:
        return Result("E11", FAIL, str(len(bad)) + " brief check(s) the titles miss", bad)
    if unit_unknown:
        return Result("E11", CANNOT_RUN, "the brief asks for money and no time unit was "
                      "given (--time-unit), so 'a title leads with a dollar figure in the "
                      "brief's unit' cannot be tested; every question has a title")
    return Result("E11", PASS, "every one of " + str(len(brief_questions)) + " brief "
                  "questions has a title"
                  + (", and a title leads with a dollar figure" if money_asked else
                     "; no question asks for money"))


def parse_deck(text):
    p = DeckParser()
    p.feed(text)
    p.close()
    slides = [n for n in p.root.walk() if _is(n, "slide")]
    # A slide nested inside another slide is a layout div that happens to share the
    # class name; keep only the outermost.
    top = []
    for s in slides:
        anc, nested = s.parent, False
        while anc is not None:
            if _is(anc, "slide"):
                nested = True
                break
            anc = anc.parent
        if not nested:
            top.append(s)
    return top, p.style_blocks


def convention_report(slides):
    rows = []
    for i, s in enumerate(slides, 1):
        rows.append({
            "page": i,
            "tracker": len(_find(s, "tracker")),
            "sticker": len(_find(s, "sticker")),
            "source": len(_find(s, "source")),
            "takeaway": len(_find(s, "takeaway")),
            "lede": len(_find(s, "lede")),
            "charts": len(_charts(s)),
            "tables": len(_tables(s)),
        })
    return rows


def run_checks(slides, style_blocks, bold_cap=DEFAULT_BOLD_CAP, deck_path=None,
               frame_ctx=None, brief_questions=None, time_unit=None, banned_rows=None):
    out = [] if deck_path is None else [check_r1(deck_path)]
    return out + [
        check_a2(slides),
        check_a4(slides),
        check_a8(slides),
        check_b4(slides),
        check_b5(slides),
        check_b7(slides, bold_cap),
        check_b11(slides, frame_ctx),
        check_b12(slides),
        check_b13(slides, banned_rows),
        check_c2(slides),
        check_c7(slides),
        check_c11(slides, style_blocks),
        check_c13(slides),
        check_c16(slides, time_unit),
        check_d1(slides),
        check_e11(slides, brief_questions, time_unit),
    ] + ([] if deck_path is None else [check_f15(deck_path, frame_ctx)])


def read_brief(path):
    """One question per non-blank line; lines starting with # are comments."""
    if not path:
        return None
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("deck", help="rendered deck HTML")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--convention-report", action="store_true",
                    help="print what the class conventions matched, per page")
    ap.add_argument("--bold-cap", type=int, default=DEFAULT_BOLD_CAP)
    ap.add_argument("--frame", default=None,
                    help="frame.yaml holding the lede_claims register B11 reads "
                         "(default: frame.yaml beside the deck)")
    ap.add_argument("--brief", default=None,
                    help="E11: the brief's questions, one per line")
    ap.add_argument("--time-unit", default=None, choices=sorted(set(_TIME_UNITS.values())),
                    help="C16/E11: the time unit the brief asks for (e.g. month)")
    args = ap.parse_args(argv)

    path = Path(args.deck)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        print("cannot read " + str(path) + ": " + str(e), file=sys.stderr)
        return 4

    slides, style_blocks = parse_deck(text)
    if not slides:
        print("no pages found in " + str(path) + ": nothing matched the slide "
              "convention " + str(CONVENTION["slide"]), file=sys.stderr)
        return 4

    try:
        brief = read_brief(args.brief)
    except OSError as e:
        print("cannot read brief " + str(args.brief) + ": " + str(e), file=sys.stderr)
        return 4
    results = run_checks(slides, style_blocks, args.bold_cap, deck_path=path,
                         frame_ctx=frame_context(path, args.frame),
                         brief_questions=brief, time_unit=args.time_unit)

    fails = [r for r in results if r.state == FAIL]
    cannot = [r for r in results if r.state == CANNOT_RUN]
    executed = len(results) - len(cannot)
    under_floor = executed < MIN_EXECUTED

    payload = {
        "deck": str(path),
        "pages": len(slides),
        "results": [r.as_dict() for r in results],
        "counts": {"pass": len(results) - len(fails) - len(cannot),
                   "fail": len(fails), "cannot_run": len(cannot),
                   "executed": executed},
        "clean": not fails and not under_floor,
        "under_coverage_floor": under_floor,
        "fully_covered": not fails and not cannot,
        "delegated_not_checked_here": {
            "needs_semantics": ["A10 provenance tier per number",
                                "C13 ratio recomputation",
                                "C14 breakdown conservation",
                                "B1/B8 verb and adjective quality",
                                "C16 denominator and volume-basis axes"],
            "process_not_artifact": ["E8 the cut pass", "E7 the read-surface audit",
                                     "E1 the ledes test"],
        },
    }
    if args.convention_report:
        payload["convention_report"] = convention_report(slides)

    if args.json:
        print(json.dumps(payload, indent=2))
        return 2 if (fails or under_floor) else 0

    print("\ndeck: " + str(path))
    print("pages: " + str(len(slides)) + "\n")
    for r in results:
        icon = {PASS: "ok  ", FAIL: "FAIL", CANNOT_RUN: "----"}[r.state]
        print("  [" + icon + "] " + r.rule.ljust(5) + " " + r.detail)
        for o in r.offenders:
            print("          - " + o)
    c = payload["counts"]
    print("\n  " + str(c["pass"]) + " pass, " + str(c["fail"]) + " fail, "
          + str(c["cannot_run"]) + " cannot run (" + str(c["executed"])
          + " actually executed)")
    print("  clean=" + str(payload["clean"])
          + "  fully_covered=" + str(payload["fully_covered"]))
    if args.convention_report:
        print("\n  convention report (what the class names matched):")
        for row in payload["convention_report"]:
            print("   ", json.dumps(row))
    if under_floor:
        print("\n  UNDER COVERAGE FLOOR: only " + str(executed)
              + " check(s) executed (min " + str(MIN_EXECUTED) + "). This deck has not "
              "been meaningfully tested and is NOT clean regardless of failures.")
    if cannot:
        print("\n  NOTE: a CANNOT_RUN is not a pass. Those rules were not tested.")
    print()
    return 2 if (fails or under_floor) else 0


if __name__ == "__main__":
    sys.exit(main())
