#!/usr/bin/env python3
"""
artifact_vocab.py — Single source of truth for the artifacts the user sends people.

Why this exists (the same reason stage_vocab.py exists). Until 2026-10-26
`data/outreach-log.md` had no artifact column, and rows written before then still have an
empty one: for them the only signal that a CV rode along with a message is free text in the
Summary cell ("... , CV attached", "resume attached (010526-placeholder.pdf)", "sent
tailored resume (010226-placeholder.pdf)"). Two consumers need to answer "does this
sentence name artifact X?" — outreach_status.py (scoping `delivered` to an artifact) and
check_prep_doc.py (extracting the artifact out of a suppressive sentence). If they
answered it with two private regexes they would drift, and a drift here is not cosmetic:
it re-opens the suppressive-claim defect, where a prep doc asserted "CV already sent, do not
re-offer it" about a CV that had never been delivered.

Stdlib only (re, unicodedata) — safe to import anywhere in tools/.
"""
import re
import unicodedata

# Canonical tokens, in canonical order. find_in_text() returns hits in this order so its
# output is deterministic regardless of where the words appear in the sentence.
#
# The last five (2026-10-26) exist for the outreach-log Artifact cell (`<type>:<ref>`):
# page = a hosted single page or playbook; demo = an app or tool built on the reader's
# product or domain; takehome = an assigned exercise deliverable; note = a research note,
# planner or doc answering a stated problem; none = nothing rode along (an EMPTY cell
# means "not recorded", which is a different claim). They are CANONICAL only, with no
# free-text alias: "playbook", "use case" and "thank-you note" are plain English in a
# Summary cell, and an alias would make find_in_text() report them as artifacts.
CANONICAL = ("cv", "cover-letter", "deck", "portfolio", "writeup", "link",
             "page", "demo", "takehome", "note", "none")

# Surface forms -> canonical token. Matched case-insensitively and \b-anchored as
# PHRASES (so "cover letter" matches without the hyphen). Keep every alias here rather
# than in a consumer; a consumer that adds a private alias is the drift this module bans.
ALIASES = {
    "cv": "cv",
    "resume": "cv",
    "résumé": "cv",
    "cover letter": "cover-letter",
    "cover-letter": "cover-letter",
    "deck": "deck",
    "presentation": "deck",
    "slides": "deck",
    "portfolio": "portfolio",
    "work samples": "portfolio",
    "write-up": "writeup",
    "writeup": "writeup",
    "memo": "writeup",
    "one-pager": "writeup",
    "link": "link",
    "github": "link",
    "demo": "demo",
}


def _fold(text: str) -> str:
    """Casefold and strip accents so 'Résumé' and 'resume' are the same surface form."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold()


# Longest-first so "cover letter" wins over a bare "letter"-shaped prefix and
# "work samples" is never shadowed. Hyphens are matched literally; \b around a phrase
# whose edge char is non-word (e.g. a trailing hyphen) would never fire, so the anchors
# are applied conditionally.
def _compile(alias: str) -> re.Pattern:
    folded = _fold(alias)
    left = r"\b" if folded[:1].isalnum() else ""
    right = r"\b" if folded[-1:].isalnum() else ""
    # Split on the separators FIRST, then escape each part, then rejoin with a flexible
    # separator. Escaping the whole phrase and substituting afterwards corrupts the
    # pattern -- re.escape() escapes the space itself, so the backslash it leaves behind
    # turns the replacement's "[" into a literal bracket and the phrase never matches.
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", folded) if p]
    body = r"[\s\-]+".join(parts)
    return re.compile(left + body + right)


_ALIAS_PATTERNS = [
    (_compile(alias), canon)
    for alias, canon in sorted(ALIASES.items(), key=lambda kv: -len(kv[0]))
]


def valid_tokens() -> list[str]:
    """The canonical artifact tokens, in canonical order."""
    return list(CANONICAL)


def canonicalize(token: str) -> str | None:
    """Map a single token/alias to its canonical form, or None if unknown."""
    folded = _fold(token).strip()
    if folded in CANONICAL:
        return folded
    return ALIASES.get(folded) or ALIASES.get(re.sub(r"[\s\-]+", " ", folded))


def check_cell(cell: str) -> str | None:
    """Validate one outreach-log Artifact cell. None if valid, else the reason it is not.

    Valid: empty (not recorded), exactly `none`, or `<type>:<ref>` where `type` is a
    CANONICAL token spelled canonically (an alias such as `resume:` is refused, so the
    column holds one spelling per type) and `ref` is non-empty. Both outreach_status.py's
    parser and its row writer call this, so the reader and the writer cannot disagree.
    """
    if cell == "" or cell == "none":
        return None
    kind, _, ref = cell.partition(":")
    if kind not in CANONICAL or kind == "none":
        return f"unknown artifact type {kind!r}; valid: {valid_tokens()}"
    if not ref.strip():
        return f"artifact {cell!r} needs a ref: write {kind}:<url, path or label>"
    return None


def find_in_text(text: str) -> list[str]:
    """Canonical artifact tokens named anywhere in `text`, deduped, in canonical order.

    This is the function that reads an outreach-log Summary cell or a suppressive
    sentence. It is deliberately phrase-based and not word-based: "cover letter" is two
    words and one artifact.
    """
    folded = _fold(text)
    found = {canon for pattern, canon in _ALIAS_PATTERNS if pattern.search(folded)}
    return [tok for tok in CANONICAL if tok in found]


# ------------------------------------------------------- transmission sense (v1)
#
# find_in_text() answers "does this sentence NAME artifact X?". That is the right
# question for check_prep_doc.py (which artifact is a suppressive sentence about?) and
# the WRONG question for outreach_status.py's `delivered`, because a Summary cell names
# an artifact in plenty of non-transmission senses. Verified against the live log on
# 2026-08-12, naming-but-not-sending accounts for 8 of 16 artifact-bearing rows:
#
# The four shapes, INVENTED here to stand in for the private cells rather than quoted
# (the live log is gitignored and its rows name real people and companies):
#
#   "... proposed times, said a CV could follow"  -> offered, never sent
#   "... deck to follow next week"                -> promised, not yet sent
#   "... no CV this time, happy to send one"      -> explicitly withheld
#   "Re: the resume thread"                       -> a thread NAME, not a send
#
# Treating those as receipt evidence reproduces the exact 2026-08-10 defect from the
# other direction: the merely-offered row carries `Replied`, so a naive artifact scope
# returns delivered:true for a CV that was never sent, and the suppressive sentence is
# re-authorized. This function is the gate.
#
# NEAREST-MARKER-WINS. Within a 70-char window of the artifact mention, find the closest
# transmission marker and the closest non-transmission marker; the artifact counts as
# transmitted only if a positive marker exists and is strictly closer than any negative.
# A positive verb with a negation on it ("not sent", "no resume attached") is a negative
# marker, and an artifact with a negation on it ("no CV", "not the CV") is never a send.
# Proximity (not mere presence) is what separates "request for a current resume,
# attached 010226-placeholder.pdf" (sent) from "a CV could follow" (not sent).
#
# The failure mode is deliberately asymmetric: a missed send yields `delivered: unknown`,
# which renders as "offer it again if asked" -- harmless. A false send yields
# `delivered: true`, which unlocks suppression. When in doubt this returns nothing.
#
# Both lists are versioned; extend them only together with a test case.
TRANSMISSION_MARKERS_VERSION = 2

_POSITIVE_MARKERS = re.compile(
    r"\b(attach(?:ed|ing|es)?|enclos(?:ed|ing)|sent|sending|shared|included)\b"
    r"|\b\d{6}-[a-z]+\.pdf\b"
)
_NEGATIVE_MARKERS = re.compile(
    r"\b(offer(?:ed|ing|s)?|promis(?:ed|es|ing)|will\s+send"
    r"|ask(?:ed|ing|s)?\s+for|request(?:ed|ing|s)?(?:\s+for)?)\b"
    r"|send-"
)

# Words are joined by spaces or hyphens only, so a comma, a period or a bracket ends the
# reach of a negation: "no changes, CV attached" and "CV sent, no reply" stay sends.
_SEP = r"[\s\-]+"
_NEGATOR = (r"\b(?:not|never|no|none|nothing|without|cannot|neither|nor"
            r"|(?:did|do|does|has|have|had|was|were|is|are|wo|ca|could|would|should)n['\u2019]?t)")
_DETERMINER = r"(?:a|an|any|the|my|his|her|their|our|your|this|that)"
# Words that may stand between a negation and its verb ("has not yet been sent").
_FILLER = (r"(?:yet|been|be|being|was|were|is|are|has|have|having|had|get|got|ever|even"
           r"|actually|currently|previously|already|longer|one|it|them|" + _DETERMINER + ")")
# Up to three describing words before the artifact ("no tailored resume"). A word listed
# here starts another statement ("no reply since the CV was sent") or lifts the negation
# ("not only the CV"), so the negation does not reach past it.
_DESCRIBER = (r"(?!(?:so|and|but|or|nor|then|since|because|as|after|before|when|while|until"
              r"|if|to|on|for|from|of|about|with|i|we|he|she|they|only|just|merely"
              r"|reply|replied|response|answer|sent|sending|shared|included"
              r"|attach\w*|enclos\w*)\b)[\w'\u2019]+")
# Each pattern once: "resume" and its accented form fold to the same one, and a repeated
# alternative makes a long list of artifacts take exponential time.
_ARTIFACT = (r"(?:" + "|".join(dict.fromkeys(p.pattern for p, _ in _ALIAS_PATTERNS))
             + r"|\b(?:attachments?|files?|documents?)\b)")
_NAMED = rf"(?:{_DESCRIBER}{_SEP}){{0,3}}?{_ARTIFACT}"
_NAMED_LIST = rf"{_NAMED}(?:{_SEP}(?:or|nor){_SEP}{_NAMED})*"
_NEGATED_ARTIFACT = re.compile(rf"{_NEGATOR}{_SEP}{_NAMED_LIST}")
_NEGATED_VERB = re.compile(
    rf"{_NEGATOR}{_SEP}(?:{_FILLER}{_SEP}){{0,4}}"
    rf"(?:{_NAMED_LIST}{_SEP}(?:{_FILLER}{_SEP}){{0,4}})?"
    rf"(?:{_POSITIVE_MARKERS.pattern})(?:{_SEP}(?:or|nor){_SEP}(?:{_POSITIVE_MARKERS.pattern}))*"
)
_CLAUSE_BREAK = re.compile(r"[,;()\n\u2013\u2014]|[.:](?=\s|$)|\bbut\b")

_WINDOW = 70


def _distance(start: int, end: int, span: tuple[int, int]) -> int:
    """Characters between the [start,end) mention and a marker span; 0 when they overlap."""
    if span[0] < end and span[1] > start:
        return 0
    return min(abs(span[0] - end), abs(start - span[1]))


def _nearest(start: int, end: int, spans: list[tuple[int, int]]) -> int | None:
    """Distance from the [start,end) mention to the closest span, or None beyond _WINDOW."""
    near = [d for d in (_distance(start, end, s) for s in spans) if d <= _WINDOW]
    return min(near, default=None)


def _same_clause(folded: str, start: int, end: int, span: tuple[int, int]) -> bool:
    """True when no clause break stands between the mention and the marker span."""
    return not _CLAUSE_BREAK.search(folded, min(end, span[1]), max(start, span[0]))


def find_transmitted_in_text(text: str) -> list[str]:
    """Canonical artifacts this text says were actually SENT, in canonical order.

    Conservative by design -- see the note above. Use this for receipt reasoning;
    use find_in_text() when you only need to know which artifact is being discussed.
    """
    folded = _fold(text)
    denied = [m.span() for m in _NEGATED_VERB.finditer(folded)]
    left_out = [m.span() for m in _NEGATED_ARTIFACT.finditer(folded)]
    sends = [m.span() for m in _POSITIVE_MARKERS.finditer(folded)
             if not any(a <= m.start() < b for a, b in denied)]
    withheld = [m.span() for m in _NEGATIVE_MARKERS.finditer(folded)]
    found = set()
    for pattern, canon in _ALIAS_PATTERNS:
        if canon in found:
            continue
        for match in pattern.finditer(folded):
            start, end = match.span()
            if any(a <= start < b for a, b in left_out):
                continue
            # "sent the deck, CV not shared": the deck has its own send in its own clause,
            # so a denial in another clause is about something else.
            own_send = any(_distance(start, end, s) <= _WINDOW
                           and _same_clause(folded, start, end, s) for s in sends)
            own_denials = [s for s in denied if _distance(start, end, s) <= _WINDOW
                           and _same_clause(folded, start, end, s)]
            # "did not attach the CV, sent the deck": the send next door is the deck's.
            if own_denials and not own_send:
                continue
            denials = own_denials if own_send else denied
            positive = _nearest(start, end, sends)
            negative = _nearest(start, end, withheld + denials)
            if positive is not None and (negative is None or positive < negative):
                found.add(canon)
                break
    return [tok for tok in CANONICAL if tok in found]


def main() -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Artifact-token vocabulary.")
    parser.add_argument("--canonicalize", metavar="TOKEN")
    parser.add_argument("--find-in-text", metavar="TEXT")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()

    if args.list:
        print(json.dumps({"valid_tokens": valid_tokens()}))
        return 0
    if args.find_in_text is not None:
        print(json.dumps({"text": args.find_in_text, "artifacts": find_in_text(args.find_in_text)}))
        return 0
    if args.canonicalize is not None:
        canon = canonicalize(args.canonicalize)
        if canon is None:
            print(json.dumps({
                "error": f"unknown artifact token: {args.canonicalize}",
                "valid_tokens": valid_tokens(),
            }))
            return 4
        print(json.dumps({"input": args.canonicalize, "canonical": canon}))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
