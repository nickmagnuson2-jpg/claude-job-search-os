#!/usr/bin/env python3
"""List every number in a deck's downstream files (draft email, speaker notes) that the deck
no longer says.

WHY (S6, swarm 121426). On a real deck the slides changed after the email was drafted:
the email still carried figures the deck had since replaced, and an approximate count
stood beside its exact form in the deck itself. Each was found by a person reading. This
compares numbers mechanically.

WHAT IT REPORTS, per number in a downstream file:
  same      the deck shows the same value (format may differ: $59,600 and $59.6K are one value)
  rounded   the deck shows a value within half this number's precision (or the deck's, when
            the deck writes it with ~) and within 5% (370 against 373; $60K against $59.6K)
  missing   the deck shows no value of this kind that close: a stale or invented number

A number's kind is money ($), percent (%) or plain, and only like kinds are compared, so
"80" never matches "80%". Precision comes from the digits written: decimals give 10^-d, an
integer's trailing zeros give 10^t, scaled by a K or M suffix.

SIGNS: a leading - or U+2212 is a minus sign (-5% is not 5%), unless a letter or digit
stands right before it, in which case it joins two parts (2026-01-05, pre-5).

BANDS: a hyphen pair is a band, and both ends are compared, when either end carries $, %,
K or M (10-20%, $10-20K) or the joiner is an en dash (10–20). % and K/M carry to the left
end, $ to the right. A bare hyphen pair (12-14) is a date as often as a band, so it stays
skipped as joined and is counted in the summary.

WHAT IT SKIPS, and counts as skipped (never silently dropped): calendar years written
alone, numbers that are part of a date, id or hyphen-joined digit run (2026-01-05,
20260101-000000), numbers glued to letters (v4, Q1, 9cc0de), numbers after the
words slide, page, step, row, column or section, and list markers (a line starting
"1." or "3)").

The direction is downstream to deck only. A deck number the email never mentions is not a
defect; an email number the deck does not support is.

Exit codes: 0 every compared number is "same"; 1 at least one is "rounded" or "missing";
4 a file could not be read or the deck has no slides.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/deck_sync.py <deck.html> <file>... [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too
from count_report import format_line
from render_slides import slide_texts

# A number as written in prose: optional ~ and $, digits with thousands commas, optional
# decimals, optional K/M suffix or %. The lookarounds and the skip rules below decide
# whether it is a quantity at all.
NUMBER = re.compile(
    r"(?:(?<![^\W_])(?P<sign>[-\u2212]))?"
    r"(?P<approx>~)?(?P<money>\$)?(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"
    r"(?P<suffix>[KkMm](?![A-Za-z]))?(?P<pct>%)?"
)
# Two unsigned numbers joined by a hyphen or en dash, not part of a longer run.
_BODY = r"~?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[KkMm](?![A-Za-z]))?%?"
BAND = re.compile(
    rf"(?<![\w./:\-\u2013\u2212])(?P<lo>{_BODY})(?P<dash>[-\u2013])(?P<hi>{_BODY})"
    r"(?![\w/:]|[-\u2013\u2212.]\d)"
)
REF_WORDS = ("slide", "slides", "page", "pages", "step", "steps", "row", "rows",
             "column", "columns", "section", "sections", "p.", "pp.")
SKIP_YEAR = "calendar year"
SKIP_JOINED = "part of a date, id or digit run"
SKIP_GLUED = "glued to letters"
SKIP_REF = "a slide/page/step reference"
SKIP_LIST = "a list marker"
REL_TOL = 0.05


@dataclass(frozen=True)
class Num:
    raw: str
    value: float
    kind: str        # "money" | "percent" | "plain"
    unit: float      # the precision the writer used
    line: int
    approx: bool = False   # written with a leading ~


def _skip_reason(text: str, m: re.Match, in_band: bool = False) -> str | None:
    s, e = m.start(), m.end()
    before = text[s - 1] if s > 0 else ""
    after = text[e] if e < len(text) else ""
    after2 = text[e + 1] if e + 1 < len(text) else ""
    if not in_band:
        if before.isalpha() or before.isdigit() or after.isalpha() or after.isdigit():
            return SKIP_GLUED
        if (before in "-/:\u2013" and s > 1 and text[s - 2].isdigit()) or \
                (after in "-/:\u2013" and after2.isalnum()):
            return SKIP_JOINED
    bare = not any(m.group(g) for g in ("sign", "approx", "money", "dec", "suffix", "pct"))
    if (bare and after != "" and after in ".)" and (after2 == "" or after2.isspace())
            and text[text.rfind("\n", 0, s) + 1:s].strip() == ""):
        return SKIP_LIST
    words = text[:s].split()
    if words and words[-1].lower().rstrip(".") in {w.rstrip(".") for w in REF_WORDS}:
        return SKIP_REF
    if (not m.group("money") and not m.group("pct") and not m.group("suffix")
            and not m.group("dec") and "," not in m.group("int")
            and len(m.group("int")) == 4 and 1900 <= int(m.group("int")) <= 2099):
        return SKIP_YEAR
    return None


def _to_num(m: re.Match, line: int, carry: dict | None = None) -> Num:
    carry = carry or {}
    digits = m.group("int").replace(",", "")
    dec = m.group("dec")
    suffix = m.group("suffix") or carry.get("suffix") or ""
    mult = {"k": 1e3, "m": 1e6}.get(suffix.lower(), 1.0)
    value = float(digits + ("." + dec if dec else "")) * mult
    if m.group("sign"):
        value = -value
    if dec:
        unit = 10.0 ** -len(dec)
    else:
        trailing = len(digits) - len(digits.rstrip("0"))
        unit = 10.0 ** trailing if digits.strip("0") else 1.0
    pct = m.group("pct") or carry.get("pct")
    money = m.group("money") or carry.get("money")
    kind = "percent" if pct else "money" if money else "plain"
    return Num(m.group(0), value, kind, unit * mult, line, bool(m.group("approx")))


def extract(text: str) -> tuple[list[Num], dict[str, int]]:
    """Every quantity in `text`, and a count of what was skipped by reason."""
    nums: list[Num] = []
    skipped: dict[str, int] = {}
    carry: dict[int, dict] = {}   # band end start offset -> units carried from the other end
    for b in BAND.finditer(text):
        lo, hi = NUMBER.fullmatch(b.group("lo")), NUMBER.fullmatch(b.group("hi"))
        unit = any(x.group(g) for x in (lo, hi) for g in ("money", "suffix", "pct"))
        if not (unit or b.group("dash") == "\u2013"):
            continue
        carry[b.start("lo")] = {"pct": hi.group("pct"), "suffix": hi.group("suffix")}
        carry[b.start("hi")] = {"money": lo.group("money")}
    for m in NUMBER.finditer(text):
        in_band = m.start() in carry
        reason = _skip_reason(text, m, in_band)
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        nums.append(_to_num(m, text.count("\n", 0, m.start()) + 1, carry.get(m.start())))
    return nums, skipped


def classify(n: Num, deck: list[Num]) -> tuple[str, list[str]]:
    """Return ("same" | "rounded" | "missing", the deck spellings that matched)."""
    like = [d for d in deck if d.kind == n.kind]
    same = [d.raw for d in like if abs(d.value - n.value) <= 1e-9 * max(1.0, abs(n.value))]
    if same:
        return "same", sorted(set(same))
    near = []
    for d in like:
        diff = abs(d.value - n.value)
        scale = max(abs(d.value), abs(n.value))
        # The downstream number's own precision decides; the deck's counts only when the
        # deck marks its value as approximate. A deck "20" (the band 10 to 20) is exact,
        # so a spoken "22" is not a rounding of it.
        unit = max(n.unit, d.unit) if d.approx else n.unit
        if diff <= unit / 2 and (scale == 0 or diff / scale <= REL_TOL):
            near.append(d.raw)
    if near:
        return "rounded", sorted(set(near))
    return "missing", []


def compare(deck_html: str, files: dict[str, str]) -> dict:
    """Classify every number in each downstream file against the deck's slide text."""
    texts = slide_texts(deck_html)
    deck_nums, _ = extract("\n".join(texts))
    rows = []
    skipped: dict[str, int] = {}
    for name, text in files.items():
        nums, sk = extract(text)
        for k, v in sk.items():
            skipped[k] = skipped.get(k, 0) + v
        for n in nums:
            state, matched = classify(n, deck_nums)
            rows.append({"file": name, **asdict(n), "state": state, "deck": matched})
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in ("same", "rounded", "missing")}
    return {"slides": len(texts), "deck_numbers": len(deck_nums), "rows": rows,
            "counts": counts, "skipped": skipped}


def summary_line(result: dict) -> str:
    compared = len(result["rows"])
    return format_line(
        "numbers in the downstream files, compared with the deck",
        population=compared + sum(result["skipped"].values()),
        included=compared, excluded=result["skipped"])


def mismatches(result: dict) -> list[dict]:
    return [r for r in result["rows"] if r["state"] != "same"]


def render_text(result: dict) -> str:
    out = [summary_line(result),
           "same %(same)d | rounded %(rounded)d | missing %(missing)d" % result["counts"]]
    for r in mismatches(result):
        deck = ", ".join(r["deck"]) or "-"
        out.append(f"  {r['state']:8} {r['file']}:{r['line']}  {r['raw']}  deck: {deck}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("deck")
    ap.add_argument("files", nargs="+", help="draft email, speaker notes, any downstream text")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        html = Path(a.deck).read_text(encoding="utf-8")
        files = {f: Path(f).read_text(encoding="utf-8") for f in a.files}
    except OSError as exc:
        print("cannot read: %s" % exc, file=sys.stderr)
        return 4
    result = compare(html, files)
    if result["slides"] == 0:
        print("no slide elements found in %s" % a.deck, file=sys.stderr)
        return 4
    print(json.dumps(result, indent=2) if a.json else render_text(result))
    return 1 if mismatches(result) else 0


if __name__ == "__main__":
    raise SystemExit(main())
