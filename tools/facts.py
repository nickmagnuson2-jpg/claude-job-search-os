#!/usr/bin/env python3
"""facts.py -- one dated record per fact about the owner, one resolve(), one sweep.

KB pilot builds 1 and 2 (output/kb-research/112626-KB-S5-vs-S5B-comparison.md section 3).

WHY
---
A ruling from the owner updates one store; the copies are never swept, so a stale title
reaches a CV or an outreach email. The measured cases: 4 of 29 multi-store facts had a
disagreeing copy, each left behind by a ruling, and one stale form reached a sent email.
This tool gives each keyed fact ONE record at its home, a resolve() every reader imports,
and a sweep that lists the copies and artifacts still stating an old or banned form.

THE RECORD (one line, opened and closed on that line, under the field it describes)
-----------------------------------------------------------------------------------
    <!-- fact: <key> | as_of: YYYY-MM-DD | source: owner "<words>" | forms: cv=<v>; prose=<v>
         | rule: <text> | banned: "<form>"; "<form>" generic
         | supersedes: "<old>" until cv YYYY-MM-DD, prose YYYY-MM-DD, source owner -->

(shown wrapped here; a real record is a single line). Parts are separated by " | ".

- source is one of three disjoint kinds: `owner "<verbatim words>"`, `owner_file <path>`
  (copied from a file the owner wrote), `agent [<detail>]` (an extraction or inference).
- forms: one or more `audience=value`, separated by `;` before the next `audience=`.
- banned: forms that were never correct. `generic` after a form marks one other people
  also hold (a title contacts have), which counts only on a line anchored to the owner.
- supersedes: forms that were correct until a date, per audience or for all (`until DATE`).

RESOLUTION (the owner's ruling, 2026-11-26 14:09: "Your words first, then date")
-------------------------------------------------------------------------------
Highest source rank wins (owner > owner_file > agent); within a rank, the latest as_of. An
agent value never displaces an owner value, however new. Two records of the same rank and
date with different values are a conflict: get refuses (exit 2) rather than pick one.

HOMES are read at call time, never cached: data/projects/*.md, data/profile.md and
data/goals.md. `--records <file>` reads records from one other file instead (tests, and a
real-data run before any record is written into a home).

EXIT CODES (absence is never printed as a value)
------------------------------------------------
  get:      0 value printed | 3 NO RECORD (not evidence the fact is false)
            | 2 error: a malformed or conflicting record, or a home unreadable or sealed
  validate: 0 every record parses and none conflicts | 1 a malformed or conflicting record
            (listed in its JSON) | 2 a home or the records file is unreadable or sealed
  sweep:    0 no stale form | 1 stale forms listed | 2 a scope is empty, unreadable or
            sealed, no records, or a malformed or conflicting record
  owner:    0 the header fields as JSON | 2 no profile, or no Name line
  owner-literals: 0 none outside the allowlist and no stale allow entry | 1 literals
            listed, or an allow entry whose file no longer holds one | 2 no profile, a
            profile without a Name line, or an unreadable allowlist (never a clean 0)
  set:      0 written, or already present (unchanged) | 1 the record is malformed, not one
            closed record on one line, or conflicts with a record in the homes
            | 2 the file is not a home, the anchor matches 0 or 2+ lines, or a home is
            unreadable, sealed or already holds a malformed record

`set` is the ONE writer of a record (owner ruling, 2026-11-28: every governed state needs a
codified writer). It validates with the same parser and resolve() the readers use, then
writes the line under the field it describes, indented, after any record already there.

Every real key and value lives in gitignored files; this file holds only generic code.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from source_corrections import COMMENT_RE  # noqa: E402  (one comment pattern, by import)

SOURCE_RANK = {"agent": 0, "owner_file": 1, "owner": 2}
HOME_GLOBS = ("data/projects/*.md",)
HOME_FILES = ("data/profile.md", "data/goals.md")

RECORD_START = re.compile(r"<!--\s*fact\s*:", re.I)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
AUD_SPLIT = re.compile(r";\s*(?=[A-Za-z_]+\s*=)")
QUOTED_ITEM = re.compile(r'"([^"]+)"([^"]*)')
OVERRIDE_RE = re.compile(r"<!--\s*fact-ok\s*:\s*(.*?)\s*-->", re.I)
FACT_COMMENT_RE = re.compile(r"<!--\s*fact\s*:.*?-->", re.I)


class Unreadable(Exception):
    """A home or scope cannot be read. Callers fail closed (exit 2)."""


class Malformed(Exception):
    """A record line does not parse."""


class Conflict(Exception):
    """Two records of the same source rank and date disagree."""


@dataclass
class Superseded:
    text: str
    until: dict            # audience -> date; "*" means every audience
    source: str


@dataclass
class Record:
    key: str
    as_of: date
    source_kind: str
    source_detail: str
    forms: dict
    rule: str = ""
    banned: list = field(default_factory=list)       # [(text, generic: bool)]
    supersedes: list = field(default_factory=list)   # [Superseded]
    path: str = ""
    line: int = 0

    def value(self, audience: str | None = None) -> str | None:
        if audience:
            return self.forms.get(audience)
        return next(iter(self.forms.values()), None)


# ---------------------------------------------------------------- parsing

def _date(s: str, what: str) -> date:
    s = s.strip()
    if not DATE_RE.match(s):
        raise Malformed(f"{what}: not YYYY-MM-DD: {s!r}")
    try:
        return date.fromisoformat(s)
    except ValueError as e:
        raise Malformed(f"{what}: {e}") from e


def _source(s: str) -> tuple[str, str]:
    s = s.strip()
    kind, _, rest = s.partition(" ")
    rest = rest.strip()
    if kind == "owner":
        m = re.fullmatch(r'"(.+)"', rest)
        if not m or not m.group(1).strip():
            raise Malformed('source owner needs the owner\'s words in quotes')
        return kind, m.group(1)
    if kind == "owner_file":
        if not rest:
            raise Malformed("source owner_file needs the path of the owner's file")
        return kind, rest
    if kind == "agent":
        return kind, rest
    raise Malformed(f"source must be owner, owner_file or agent, not {kind!r}")


def _forms(s: str) -> dict:
    out = {}
    for part in AUD_SPLIT.split(s.strip()):
        aud, eq, val = part.partition("=")
        if not eq or not aud.strip() or not val.strip():
            raise Malformed(f"form is not audience=value: {part!r}")
        out[aud.strip()] = val.strip().rstrip(";").strip()
    if not out:
        raise Malformed("forms is empty")
    return out


def _banned(s: str) -> list:
    items = QUOTED_ITEM.findall(s)
    if not items:
        raise Malformed(f'banned needs quoted forms: {s!r}')
    return [(text, "generic" in attrs.lower()) for text, attrs in items]


def _supersedes(s: str) -> list:
    items = QUOTED_ITEM.findall(s)
    if not items:
        raise Malformed(f'supersedes needs quoted forms: {s!r}')
    out = []
    for text, attrs in items:
        attrs = attrs.strip().lstrip(";").strip()
        m = re.match(r"until\s+(.*?)(?:,\s*source\s+(\w+))?\s*;?\s*$", attrs)
        if not m:
            raise Malformed(f"supersedes {text!r} needs 'until <date>'")
        until = {}
        for chunk in m.group(1).split(","):
            bits = chunk.split()
            if len(bits) == 1:
                until["*"] = _date(bits[0], f"until for {text!r}")
            elif len(bits) == 2:
                until[bits[0]] = _date(bits[1], f"until for {text!r}")
            else:
                raise Malformed(f"until for {text!r}: {chunk!r}")
        src = m.group(2) or ""
        if src and src not in SOURCE_RANK:
            raise Malformed(f"supersedes {text!r}: unknown source {src!r}")
        out.append(Superseded(text, until, src))
    return out


def parse_record(body: str, path: str = "", line: int = 0) -> Record:
    """Parse the text inside one fact comment (everything after `fact:`)."""
    parts = [p.strip() for p in body.split(" | ")]
    key = parts[0].strip()
    if not key or " " in key:
        raise Malformed(f"bad key {key!r}")
    fields = {}
    for p in parts[1:]:
        name, colon, val = p.partition(":")
        name = name.strip().lower()
        if not colon or name not in {"as_of", "source", "forms", "rule", "banned", "supersedes"}:
            raise Malformed(f"unknown part {p[:40]!r}")
        if name in fields:
            raise Malformed(f"part {name!r} given twice")
        fields[name] = val.strip()
    for need in ("as_of", "source", "forms"):
        if need not in fields:
            raise Malformed(f"record {key!r} has no {need}")
    kind, detail = _source(fields["source"])
    return Record(
        key=key, as_of=_date(fields["as_of"], "as_of"), source_kind=kind,
        source_detail=detail, forms=_forms(fields["forms"]), rule=fields.get("rule", ""),
        banned=_banned(fields["banned"]) if fields.get("banned") else [],
        supersedes=_supersedes(fields["supersedes"]) if fields.get("supersedes") else [],
        path=path, line=line)


def scan_text(text: str, path: str = "") -> tuple[list, list]:
    """(records, errors) for every fact comment in a text. A record must open and close on
    one line: a multi-line one would be skipped by the CV field parser, so it is an error."""
    records, errors = [], []
    for i, raw in enumerate(text.splitlines(), 1):
        if not RECORD_START.search(raw):
            continue
        comments = [m.group(1) for m in COMMENT_RE.finditer(raw)
                    if RECORD_START.match("<!--" + m.group(1))]
        # Every record start on the line must close on it: a valid record followed by an
        # unclosed one is still an error (Codex r1 F2).
        if len(comments) < len(RECORD_START.findall(raw)):
            errors.append(f"{path}:{i}: fact record does not close on its line")
            continue
        for c in comments:
            body = re.sub(r"^\s*fact\s*:", "", c, flags=re.I).strip()
            try:
                records.append(parse_record(body, path, i))
            except Malformed as e:
                errors.append(f"{path}:{i}: {e}")
    return records, errors


def home_paths(root: Path) -> list[Path]:
    """The home files. Fails closed when a named home or the projects folder is missing."""
    root = Path(root)
    paths = []
    for g in HOME_GLOBS:
        found = sorted(root.glob(g))
        if not found:
            raise Unreadable(f"no home matches {g}")
        paths += found
    for f in HOME_FILES:
        p = root / f
        if not p.is_file():
            raise Unreadable(f"home missing: {f}")
        paths.append(p)
    return paths


def load(root: Path, records_file: Path | None = None) -> tuple[list, list]:
    """(records, errors) from the homes, or from records_file when given."""
    root = Path(root)
    paths = [Path(records_file)] if records_file else home_paths(root)
    _guard_sealed(paths, root)   # a records file or a symlinked home is a read too (Fable F3)
    records, errors = [], []
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as e:
            raise Unreadable(f"{p}: {e}") from e
        rel = str(p.relative_to(root)) if p.is_absolute() and root in p.parents else str(p)
        r, e = scan_text(text, rel)
        records += r
        errors += e
    return records, errors


def resolve(candidates: list) -> Record | None:
    """The current record among candidates for one key: source rank first, then as_of.
    Raises Conflict when the top rank and date hold two different values."""
    if not candidates:
        return None
    best = max(candidates, key=lambda r: (SOURCE_RANK[r.source_kind], r.as_of))
    ties = [r for r in candidates
            if (SOURCE_RANK[r.source_kind], r.as_of) == (SOURCE_RANK[best.source_kind], best.as_of)]
    # Every part of the record, not the forms only: an amendment of banned, supersedes or
    # rule at the same rank and date was written by set, and max() kept the earlier one
    # (review r2 1353 G2 F1, P0 R2-A). The source quote and where it sits do not count.
    if any(_content(r) != _content(best) for r in ties):
        raise Conflict(f"{best.key}: {len(ties)} records of source {best.source_kind}, "
                       f"as_of {best.as_of}, disagree")
    return best


def _content(r: Record) -> tuple:
    return (r.forms, r.rule, r.banned, r.supersedes)


def current(records: list) -> dict:
    """key -> resolved record, for every key."""
    keys = {}
    for r in records:
        keys.setdefault(r.key, []).append(r)
    return {k: resolve(v) for k, v in keys.items()}


# ---------------------------------------------------------------- judging text

GUARDRAIL = re.compile(
    r"\b(?:don'?t|do\s+not|never|not|no|avoid|banned|wrong|stale|instead\s+of|rather\s+than"
    r"|supersed\w*)\b|\bwas\s+\"", re.I)
FIRST_PERSON = re.compile(r"\b(?:I|I'm|I've|my|me)\b")
ROLE_FIELD = re.compile(r"^\s*-?\s*(?:position|title|role|label)\s*:", re.I)
VOICE_SURFACE = re.compile(
    r"cover-letter|cold-outreach|follow-up|draft-email|outreach-brief|coached-answers|\.ya?ml$", re.I)


def _form_re(text: str) -> re.Pattern:
    words = [re.escape(w) for w in text.split()]
    return re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])", re.I)


def entity(key: str) -> str:
    """The part of a key after its first dot (`role_title.acme` -> `acme`); the key itself
    when it has none. Records sharing an entity correct one another's lines."""
    return key.split(".", 1)[1] if "." in key else key


GUARDRAIL_WINDOW = 4   # words before the stale form that a negation must sit in
# The window stops at the last sentence end before the form: 'never "X." Acme = <stale>'
# is a ban on X, not on the stale form (Fable 1654 F5, the Monday prep's cheat line).
# An abbreviation's period ends no sentence ("Never call Dr. Smith X" still bans X; Codex
# 1669 F1). A semicolon DOES end the clause: text cannot tell whether a negation before it
# governs the next clause ("Do not use Gizmo; X" asserts X; Codex r2 P0), so the window
# stops there and the error goes toward reporting a line, never toward excusing a stale form.
SENTENCE_END = re.compile(r"(\S*)([.!?;])[\"'\u201d\u2019*_)\]]*\s")
ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "st", "jr", "sr", "vs", "etc", "e.g", "i.e",
                 "no", "inc", "co", "ltd", "prof", "cf", "approx"}


def _window(text_before: str) -> str:
    start = 0
    for m in SENTENCE_END.finditer(text_before):
        word = m.group(1).lstrip("\"'\u201c\u2018*_([").lower()
        if m.group(2) == "." and word in ABBREVIATIONS:
            continue
        start = m.end()
    return " ".join(text_before[start:].split()[-GUARDRAIL_WINDOW:])


# A negation in the window excuses the form only when it governs the form: every word between
# the negation and the form is one of these. "Pat had no team as X" is not a ban on X ("no"
# governs "team"; Fable 1654 F5, the 4-word window alone excused it). The error goes toward
# reporting a line, never toward excusing a stale form.
GOVERN_FILLER = {
    "the", "a", "an", "this", "that", "it", "him", "her", "them", "me", "us", "you",
    "as", "to", "be", "been", "being", "is", "was", "are", "were", "ever", "again",
    "say", "said", "saying", "write", "wrote", "writing", "use", "used", "using", "list",
    "put", "mention", "type", "spell", "print", "refer", "label",
    "title", "titles", "form", "forms", "role", "name", "word", "phrase", "term", "line"}
# After one of these, the person being named may sit between ("Never call Dr. Smith X").
NAMING_VERBS = {"call", "called", "calling", "describe", "described", "describing",
                "name", "named", "address", "introduce", "introduced"}
_GOVERN_TOKEN = re.compile(r"[^\s\"'“”‘’*_()\[\]:,]+")


def _open_quote(text: str) -> bool:
    """A quote opened in `text` and not closed by its end: the form sits inside it."""
    return text.count('"') % 2 == 1 or text.count("“") > text.count("”")


def _governs(before: str) -> bool:
    """A guardrail word in `before` whose remaining words up to the form are filler. Two
    more shapes govern the form, both found in the real-data diff of 2026-12-01:
    a quote opened after the negation and still open at the form ('NOT "ran X"': the ban
    names the quoted phrase), and a phrase of list members or hyphenated modifiers
    ('no hands-on paid/X')."""
    for m in GUARDRAIL.finditer(before):
        rest = before[m.end():]
        if _open_quote(rest):
            return True
        names_ok = False
        for tok in _GOVERN_TOKEN.findall(rest):
            word = tok.lower()
            if word in GOVERN_FILLER:
                continue
            if word.endswith("/") or re.fullmatch(r"[a-z]+(?:-[a-z]+)+", word):
                continue
            if word.endswith(".") and word.rstrip(".") in ABBREVIATIONS:
                continue
            if word in NAMING_VERBS:
                names_ok = True
                continue
            if names_ok and tok[:1].isupper():
                continue
            break
        else:
            return True
    return False


def is_guardrail(line: str, rec: Record, related: list | None = None,
                 before: str | None = None, stale: str | None = None) -> bool:
    """A line naming a wrong form in order to ban it, or that also states a current form of
    this record or of a record about the same entity (it is documenting the correction, as
    check_zuora_principal_title.py's self-correcting exception does).

    `line` has the stale form removed, so a current name INSIDE the stale form (an old title
    that names the right principal) does not excuse it. `before` is the text just before the
    stale form: a negation counts only there ("don't say X", "not the X", "instead of X"),
    never elsewhere on the line, where "did not see" in a first-person answer would excuse
    a stale title (red team C F1, P0). None judges the whole line (callers outside the
    judge).

    `stale` is the stale form itself: a related record's form that it already contains
    does not excuse the line. "Aide to the CWO ... worked with the CWO" names the same
    principal twice; it corrects nothing (Fable 1654 F1, the Monday prep's primary-proof
    line). The record's own current forms still excuse.

    With `before`, the negation must also govern the form (_governs): "had no team as X"
    does not excuse X (Fable 1654 F5)."""
    if GUARDRAIL.search(line) if before is None else _governs(before):
        return True
    forms = list(rec.forms.values())
    forms += [v for r in (related or []) for v in r.forms.values()
              if stale is None or not _form_re(v).search(stale)]
    return any(_form_re(v).search(line) for v in forms)


def anchored(line: str, path: str, owner: str) -> bool:
    """The line is about the owner: a CV role field, the owner's name, or first person on a
    surface written in the owner's voice."""
    if ROLE_FIELD.match(line) and VOICE_SURFACE.search(path or ""):
        return True
    if owner and any(_form_re(n).search(line) for n in owner.split() if len(n) > 2):
        return True
    return bool(FIRST_PERSON.search(line) and VOICE_SURFACE.search(path or ""))


def _until(s: Superseded, audience: str, spoken_form: str = "") -> date | None:
    """The date a superseded form stopped being correct for this audience, or None when the
    record gives none for it: then the form is not stale for this audience. A date is never
    borrowed from another audience (Codex r1 F4), with one ruled exception: spoken answers
    take the written (prose) date when the record gives no spoken one (Q56 b, owner
    2026-11-28), unless the record says otherwise by naming that form as its current
    spoken form."""
    if audience in s.until:
        return s.until[audience]
    if audience == "spoken":
        if spoken_form and s.text.lower() == spoken_form.lower():
            return None
        return _until(s, "prose")
    return s.until.get("*")


def judge_text(text: str, records: dict, *, path: str, audience: str, as_at: date,
               owner: str = "") -> list[dict]:
    """Every line that states a banned form, or a superseded form past its until date as at
    `as_at`, for the resolved records. Each hit: line, key, form, kind, and `held` (why it
    does not count: guardrail, override, unanchored generic) or None when it counts."""
    best: dict = {}
    live = sorted((r for r in records.values() if r is not None), key=lambda r: r.key)
    related = {r.key: [o for o in live if o is not r and entity(o.key) == entity(r.key)]
               for r in live}
    for i, line in enumerate((text or "").splitlines(), 1):
        # A fact record names its own banned and superseded forms; that is the record, not
        # a stale copy (data/projects/*.md is in the copy scope, Fable 1654 F2).
        line = FACT_COMMENT_RE.sub(" ", line)
        for rec in live:
            # Spoken is its own audience only for a record that holds a spoken form; for
            # any other record a coached answer is judged as prose, as before.
            aud = audience if audience != "spoken" or "spoken" in rec.forms else "prose"
            checks = [(t, "banned", g) for t, g in rec.banned]
            checks += [(s.text, "superseded", False) for s in rec.supersedes
                       if (u := _until(s, aud, rec.forms.get("spoken", ""))) is not None
                       and as_at > u]
            # A stale form that sits inside one of the record's own current forms is the
            # current form, not a copy of the stale one: "Title, Dept" superseded while
            # "Title, Dept, and Head of Ops" is current (owner ruling 2026-11-28, the short
            # form superseded in writing).
            # A form that is itself stale for this audience covers nothing: the spoken
            # title can equal a form superseded in writing (review 1749.F1, 1753.F1).
            stale_texts = {t.lower() for t, _k, _g in checks}
            covered = [(c.start(), c.end()) for v in rec.forms.values()
                       if v.lower() not in stale_texts
                       for c in _form_re(v).finditer(line)]
            for form, kind, generic in checks:
                m = next((x for x in _form_re(form).finditer(line)
                          if not any(a <= x.start() and x.end() <= b for a, b in covered)), None)
                if m is None:
                    continue
                held = None
                ov = OVERRIDE_RE.search(line)
                if ov is not None:
                    held = "override" if ov.group(1).strip() else None
                before = _window(line[:m.start()])
                if held is None and is_guardrail(_form_re(form).sub(" ", line), rec,
                                                 related[rec.key], before=before, stale=form):
                    held = "guardrail"
                if held is None and generic and not anchored(line, path, owner):
                    held = "unanchored-generic"
                hit = {"path": path, "line": i, "key": rec.key, "form": form,
                       "kind": kind, "held": held, "text": line.strip()[:200]}
                # One hit per line and form. Every record naming the form is judged first;
                # a counted hit beats a held one, so record order cannot hide a violation
                # (Codex r1 F1). Records are taken in key order, so a tie is deterministic.
                slot = (i, form.lower())
                if slot not in best or (best[slot]["held"] is not None and held is None):
                    best[slot] = hit
    return list(best.values())


def owner_name(root: Path) -> str:
    """The owner's name from data/profile.md's Name line ('' when the line is absent). Raises
    Unreadable when the profile is missing or cannot be decoded, and
    when the profile resolves under a sealed tree: it is read in --records mode
    too, where the homes are not loaded and guarded (Codex follow-up F1, P0)."""
    path = Path(root) / "data/profile.md"
    _guard_sealed([path], Path(root))
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as e:
        # '' here silently dropped surname-matched CVs from the artifact scope and weakened
        # generic-form anchoring (Codex 1641 F1): an unread profile fails the run instead.
        raise Unreadable(f"data/profile.md could not be read for the owner's name: {e}") from e
    return profile_field(text, "Name")


def owner_first(root: Path) -> str:
    """The owner's first name from data/profile.md's Name line, lowercased; '' when there is
    no readable profile or Name line. Tools that still READ a label written with the owner's
    first name (calibration's declined label, run_metrics' correction source) build that
    old spelling from this at run time, so the code names no owner (S1 2026-11-29)."""
    try:
        name = profile_field(read_profile(Path(root)), "Name")
    except Unreadable:
        return ""
    parts = re.findall(r"[^\W\d_][\w'-]*", name)
    return parts[0].lower() if parts else ""


def profile_field(text: str, label: str) -> str:
    """The value of a `- **<label>:** value` line in a profile ('' when absent)."""
    m = re.search(r"^\s*-\s*\*\*" + re.escape(label) + r":\*\*\s*(.+?)\s*$", text, re.M)
    # import-cv writes '<!-- TODO: Add email -->' for a field it could not fill; that is
    # no value, not the value (review r2 1353 G4 F5, G1 F5).
    return re.sub(r"<!--.*?-->", "", m.group(1)).strip() if m else ""


def read_profile(root: Path) -> str:
    """data/profile.md's text. Unreadable when missing, undecodable or sealed."""
    path = Path(root) / "data/profile.md"
    _guard_sealed([path], Path(root))
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as e:
        raise Unreadable(f"data/profile.md could not be read: {e}") from e


# ---------------------------------------------------------------- owner literals

# Public trees the guard covers: () is every tracked file. A literal of the owner's identity
# in any tracked file reaches every other user of the repo.
# It covered tools/ and .claude/skills/ only until S1 2026-11-29 (Fable brief r1 F9): a
# token in docs/, framework/ or tests/ passed unseen.
OWNER_TREES: tuple = ()
OWNER_ALLOW = "tools/owner-literals-allow.json"


def owner_tokens(profile_text: str) -> list[str]:
    """The owner's identity literals from a profile: the full name and each name part of
    3+ letters, the e-mail, the mobile number, and the LinkedIn and GitHub handles. Read at
    call time from the gitignored profile; never written into a tracked file."""
    toks = []
    name = profile_field(profile_text, "Name")
    if name:
        toks.append(name)
        # Any script's letters, not ASCII only (review 1753.F4, 1749.F2).
        toks += [p for p in re.findall(r"[^\W\d_][\w'-]*", name) if len(p) > 2]
    for label in ("E-Mail", "Email", "Mobile", "Phone"):   # Phone too, as owner_profile reads it
        v = profile_field(profile_text, label)
        if v:
            toks.append(v)
    for label in ("LinkedIn", "GitHub"):
        handle = _handle(profile_field(profile_text, label))
        if len(handle) > 2:
            toks.append(handle)
    parts = re.findall(r"[^\W\d_]+", name)
    if len(parts) > 1:
        toks.append("".join(parts).lower())   # the joined form, as in a launchd label
    seen, out = set(), []
    for t in toks:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def owner_profile(root: Path) -> dict:
    """The owner's CV header fields, read from data/profile.md at call time. Raises
    Unreadable when the profile is missing or has no Name line: a CV with no name, or with
    someone else's, must never be built from a default."""
    text = read_profile(root)
    name = profile_field(text, "Name")
    if not name:
        raise Unreadable("data/profile.md has no '- **Name:**' line")
    # import-cv writes Address; a hand-written profile may say Location (review r2 1353 G4 F1).
    # Location only. Address is a postal line, never parsed into a CV location: two rounds of
    # address rules each made a new silent error ('P.O. Box 123, Austin, TX' -> 'P.O.'; review
    # r3 1416 G1 F1, P0; org 1e ruling 14:30). With no Location the field is empty and the
    # owner command says so (LOCATION_MISSING), a loud absence instead of a wrong value.
    loc = _first_sentence(profile_field(text, "Location"))

    def handle(label):
        return _handle(profile_field(text, label))

    stem = cv_stem(name)
    if not stem:   # '?' used to stem to 'cv' and pass as a CV name (review r3 1416 G1 F7)
        raise Unreadable(f"data/profile.md Name {name!r} has no letters or digits for a CV file name")
    return {"name": name, "header_name": name.upper(), "location": loc,
            "email": profile_field(text, "E-Mail") or profile_field(text, "Email"),
            "phone": profile_field(text, "Mobile") or profile_field(text, "Phone"),
            "linkedin": handle("LinkedIn"), "github": handle("GitHub"),
            "cv_stem": stem, "pdf_title": f"{name} - CV"}


# A period ends the location sentence unless the word before it is one of these
# abbreviations ("St. Louis, MO. Open to remote." -> "St. Louis, MO"; review 1753.F3).
_LOC_ABBREV = {"st", "ft", "mt", "pt", "dr", "mr", "ms", "mrs"}
# Credentials and generational suffixes after a surname (review 1748.F2, 1753.F6).
_NAME_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v", "phd", "mba", "md", "dds", "esq", "cpa",
                "jd", "cfa"}
# Latin letters NFKD does not decompose (review r2 1353: 'Weiß' -> 'wei', 'Møller' -> 'mller').
_UNFOLDABLE = {"ß": "ss", "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d", "Đ": "d",
               "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "þ": "th", "Þ": "th",
               "ð": "d", "Ð": "d", "ı": "i"}


def _dotted(word: str) -> bool:
    """An abbreviation whose final period is part of it: 'D.C', 'U.S' (before that period)."""
    return "." in word


LOCATION_MISSING = "no Location in profile; set Location: <City, ST>"


def _first_sentence(loc: str) -> str:
    """The location up to the first sentence end. A period followed by a lowercase word
    ends nothing ('U.S. remote, based in Austin'); an abbreviation's period ('St.') ends
    nothing; a dotted abbreviation keeps its final period ('Washington, D.C.'; review r2
    1353 G1 F6, G4 F2, G2 F6)."""
    loc = (loc or "").strip()
    for m in re.finditer(r"(\S+)\.\s+(?=(\S))", loc):
        word, nxt = m.group(1), m.group(2)
        # A lowercase word continues only after a dotted abbreviation ('U.S. remote'); after
        # any other word the period ends the sentence ('Austin, TX. open to remote'; r3 G1 F3).
        if word.lower().strip(".") in _LOC_ABBREV or (nxt.islower() and _dotted(word)):
            continue
        end = m.start(1) + len(word) + (1 if _dotted(word) else 0)
        return loc[:end].strip()
    last = loc.rsplit(None, 1)[-1] if loc else ""
    return loc if _dotted(last.rstrip(".")) else loc.rstrip(".")


def _handle(url: str) -> str:
    """The last path segment of a profile URL, without query or fragment (review 1753.F8)."""
    v = re.split(r"[?#]", (url or "").strip(), maxsplit=1)[0].rstrip("/")
    return v.rsplit("/", 1)[-1] if v else ""


def _fold(text: str) -> str:
    """Accents folded to ASCII ('Müller' -> 'Muller'; review 1749.F9)."""
    import unicodedata
    text = "".join(_UNFOLDABLE.get(c, c) for c in text)
    return "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(c))


def cv_stem(name: str) -> str:
    """The CV file stem: the surname, accents folded, lowercased, letters, digits and
    hyphens only ("Pat O'Brien-Smith" -> 'obrien-smith'). Text after a comma and a trailing
    credential or suffix are not the surname ('Pat Example, MBA', 'Pat Example Jr.').
    '' for an empty name."""
    import unicodedata
    words = unicodedata.normalize("NFC", name.split(",", 1)[0]).split()
    # Bounded: at most one pass per word, so a loop that stopped shrinking `words` would end
    # instead of hanging (mutation 112826-S2-mutation-facts.json, L622 timed out; org 1e ruling).
    for _ in range(len(words)):
        if not (len(words) > 1 and words[-1].lower().replace(".", "") in _NAME_SUFFIX):
            break
        if words[-1].lower() == "v" and len(words) < 3:
            break                     # 'Michael V': V is the surname (review r3 1416 G1 F3)
        words.pop()
    if not words:
        return ""
    # Per letter: its ASCII fold when it has one ('ü' -> 'u', 'ß' -> 'ss'), else the letter
    # itself, lowercased. A whole-word fold dropped letters with no fold ('Əliyeva' ->
    # 'liyeva') and rewrote others ('Йорданов' -> 'иорданов'; review r3 1416 G1 F1, F2).
    # '' only for a name with no letters or digits, so sent_artifact_check's no-stem guard
    # still fires (r3 G1 F7).
    out = []
    for c in words[-1]:
        f = _fold(c).lower()
        if re.fullmatch(r"[a-z0-9]+", f):
            out.append(f)
        elif c == "-" or c.isalnum():
            out.append(c.lower())
    return "".join(out).strip("-")


def _token_re(tokens: list[str]) -> re.Pattern:
    alts = sorted((re.escape(t) for t in tokens), key=len, reverse=True)
    # A dot or a hyphen may sit beside a token (a launchd label, "<Name>-words", a CLI flag
    # spelled with the name); a word character may not, so a token is never matched inside
    # a longer word, and a name followed by @ is someone's address, not the token.
    return re.compile(r"(?<![\w@])(?:" + "|".join(alts) + r")(?!\w|@)", re.I)


def tracked_files(root: Path, trees) -> list[str]:
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *trees],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Unreadable(f"git ls-files failed: {r.stderr.strip()}")
    return sorted(p for p in r.stdout.split("\0") if p)


def load_owner_allow(root: Path) -> dict:
    """path or glob -> {reason, owner}. Every entry needs a reason and an owner (the section
    or person whose change removes it); an entry without both is an error, never a pass."""
    path = Path(root) / OWNER_ALLOW
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as e:
        raise Unreadable(f"{OWNER_ALLOW}: {e}") from e
    out = {}
    for e in data.get("files", []):
        if not (isinstance(e, dict) and str(e.get("path", "")).strip()
                and str(e.get("reason", "")).strip() and str(e.get("owner", "")).strip()):
            raise Unreadable(f"{OWNER_ALLOW}: an entry needs path, reason and owner: {e!r}")
        out[e["path"]] = {"reason": e["reason"], "owner": e["owner"]}
    return out


def owner_literals(root: Path, trees=OWNER_TREES, profile_text: str | None = None) -> dict:
    """Every owner literal in tracked files under `trees`, split into counted and allowed.
    Raises Unreadable when the profile is missing or yields no tokens: no tokens means
    nothing was checked, so it is never reported clean."""
    root = Path(root)
    text = read_profile(root) if profile_text is None else profile_text
    tokens = owner_tokens(text)
    # The name is the token that matters most: an e-mail alone is not a census (1753.F9).
    if not profile_field(text, "Name"):
        raise Unreadable("data/profile.md has no Name line: no owner tokens to check")
    allow = load_owner_allow(root)
    rx = _token_re(tokens)
    # The allowlist is scanned like any tracked file: it is public, so its entries name
    # files by glob ("tools/launchd/*.plist"), never by a path that spells the owner.
    files = tracked_files(root, trees)
    hits, allowed = [], []
    for rel in files:
        try:
            body = (root / rel).read_text(encoding="utf-8")
        except UnicodeError:
            continue                      # binary file: no prose to carry a literal
        except OSError as e:
            raise Unreadable(f"{rel}: {e}") from e
        for i, line in enumerate(body.splitlines(), 1):
            for m in rx.finditer(line):
                entry = _allow_entry(rel, allow)
                (allowed if entry else hits).append(
                    {"path": rel, "line": i, "kind": _kind(m.group(0), tokens),
                     **({"entry": entry} if entry else {})})
    stale = sorted(p for p in allow if not any(h.get("entry") == p for h in allowed))
    by_tree = ({t: sum(1 for h in hits + allowed if h["path"].startswith(t)) for t in trees}
               if trees else _by_top(hits + allowed))
    return {"trees": list(trees), "files": len(files), "tokens": len(tokens),
            "counted": len(hits), "allowed": len(allowed), "by_tree": by_tree,
            "stale_allow": stale, "hits": hits,
            "allowed_files": sorted({h["path"] for h in allowed})}


def _by_top(found: list[dict]) -> dict:
    """Hits per top folder ('docs/') or top-level file ('README.md'), for a whole-repo run."""
    out: dict = {}
    for h in found:
        top = h["path"].split("/", 1)[0] + "/" if "/" in h["path"] else h["path"]
        out[top] = out.get(top, 0) + 1
    return out


def _allow_entry(rel: str, allow: dict) -> str | None:
    """The allowlist entry covering `rel`: an exact path first, else the first glob
    (fnmatch; `*` crosses folders) that matches it. None when no entry covers it."""
    if rel in allow:
        return rel
    return next((p for p in allow if fnmatch.fnmatch(rel, p)), None)


def _kind(found: str, tokens: list[str]) -> str:
    """Which kind of token matched, never the token itself (reports reach public logs)."""
    low = found.lower()
    if tokens and low == tokens[0].lower():
        return "full-name"
    if "@" in found:
        return "email"
    if any(ch.isdigit() for ch in found):
        return "number"
    if "-" in found:
        return "handle"
    return "name-part"


# ---------------------------------------------------------------- sweep (build 2)

# Coached answers are judged once, in the artifact scope (Fable F7).
# data/projects/*.md: the record homes, and the prose /generate-cv reads CV bullets from
# (Fable 1654 F2). The record comments in them are not judged as prose (judge_text).
COPY_SCOPE = ("data/profile.md", "data/project-index.md", "data/company-notes/*.md",
              "data/projects/*.md")
# "*cheatsheet*": /generate-cv names cheat sheets MMDDYY-[role]-cheatsheet.md, no hyphen
# (Fable staged-hook review F1, P0: 60 real files were outside the scope).
# "*application-answers*": /apply's employer-facing answers (Fable F2, folded in by org ruling).
# Both names were misses of a hand-kept copy of the filenames skills write; the source fix
# is one registry of skill output names that the skills and this module both read (KB
# workstream; not built here).
ARTIFACT_NAMES = ("*cover-letter*", "*prep*", "*cheat-sheet*", "*cheatsheet*", "*soft-answers*",
                  "*application-answers*",
                  "*outreach-brief*", "*cold-outreach*", "*follow-up*", "*draft-email*")
ARTIFACT_EXCLUDE = ("output/analysis/",)
LIVE_ARTIFACTS = ("coaching/coached-answers/",)   # rehearsed text, not a dated snapshot
ARTIFACT_SUFFIXES = (".md", ".yaml", ".yml", ".txt")
MMDDYY = re.compile(r"^(\d{2})(\d{2})(\d{2})-")


_HOOKS: dict = {}


def _sealed_hook(root: Path):
    """tools/check_sealed_read.py, loaded read-only with SEAL_REPO_ROOT set to `root`, so its
    own module-level resolution (the in-repo tree, the -sealed sibling, the vault folders and
    every fail-closed fallback, judged from the main checkout) is computed for this root.
    One source of truth: facts.py keeps no copy of those rules (org dc ruling; Codex/Fable
    7.F2, 9.F1, 10.F1, 10.F2 were all drift between a copy and the hook). The guard file is
    imported, never edited. Cached per root."""
    key = str(root)
    if key not in _HOOKS:
        import importlib.util
        path = Path(__file__).resolve().parent / "check_sealed_read.py"
        old = os.environ.get("SEAL_REPO_ROOT")
        os.environ["SEAL_REPO_ROOT"] = key
        try:
            spec = importlib.util.spec_from_file_location(f"_facts_sealed_{len(_HOOKS)}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # _root() reads the variable on every call, so take it inside the same window
            # the module-level constants were computed in.
            base = Path(mod._root())
        finally:
            if old is None:
                os.environ.pop("SEAL_REPO_ROOT", None)
            else:
                os.environ["SEAL_REPO_ROOT"] = old
        _HOOKS[key] = (mod, base)
    return _HOOKS[key]


def sealed_roots(root: Path) -> list[Path]:
    """Paths no scope may reach, exactly as check_sealed_read.py computes them for this root:
    its in-repo sealed tree and -sealed sibling (both of the main checkout) and its vault
    folders, including the vault's data/ whenever the hook fails closed. Raises Unreadable
    when the hook cannot be loaded: no sealed set means nothing may be read."""
    try:
        hook, base = _sealed_hook(Path(root).resolve())
        roots =[base / hook.SEALED_REL, base.parent / hook.SEALED_HOME]
        roots += [base / d for d in hook.VAULT_DIRS]
    except Exception as e:  # noqa: BLE001 -- fail closed
        raise Unreadable(f"cannot load the sealed-root rules from check_sealed_read.py: {e}")
    return sorted({p.resolve() for p in roots})


def _under(path: Path, root: Path) -> bool:
    """path is root or inside it, compared case-insensitively: this filesystem folds case,
    and so does check_sealed_read.py, so a case-variant spelling is the same folder
    (Fable 7.F1). Folding can only over-block, never let a sealed path through."""
    p, r = str(path).casefold(), str(root).casefold().rstrip("/")
    return p == r or p.startswith(r + "/")


def _guard_sealed(paths: list[Path], root: Path) -> None:
    blocked = sealed_roots(root)
    for p in paths:
        rp = p.resolve()
        if any(_under(rp, b) for b in blocked):
            raise Unreadable(f"scope reaches a sealed path: {p}")


def _audience(path: Path) -> str:
    """cv for a CV YAML, spoken for a coached answer (rehearsed speech: the owner ruled
    on 2026-11-28 that a spoken title may differ from the written one), prose otherwise."""
    if path.suffix in (".yaml", ".yml"):
        return "cv"
    if "coaching/coached-answers/" in path.as_posix():
        return "spoken"
    return "prose"


def file_date(path: Path) -> date:
    m = MMDDYY.match(path.name)
    if m:
        try:
            return date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).date()


def copy_scope(root: Path, extra: list | None = None) -> list[Path]:
    root = Path(root)
    out = []
    for g in COPY_SCOPE:
        out += sorted(p for p in root.glob(g) if p.is_file())
    out += [Path(e) if Path(e).is_absolute() else root / e for e in (extra or [])]
    return out


def artifact_scope(root: Path, owner: str) -> list[Path]:
    """Search-facing files under output/ by name, plus coached answers. A CV is a YAML
    whose name carries the owner's surname; dossiers are output/<slug>/<slug>.md."""
    root = Path(root)
    surname = cv_stem(owner)   # the stem the CV files are named with (review 1753.F2)
    out = []
    base = root / "output"
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/") + "/"
        if any(rel_dir.startswith(x) for x in ARTIFACT_EXCLUDE):
            dirnames[:] = []
            continue
        for name in filenames:
            p = Path(dirpath) / name
            low = name.lower()
            if p.suffix.lower() not in ARTIFACT_SUFFIXES:
                continue
            # The stem as a whole hyphen- or dot-delimited part of the name, not a
            # substring: stem 'ram' is not in 'frame.yaml' (review r2 1353 G3 F1).
            is_cv = (bool(surname) and p.suffix.lower() in (".yaml", ".yml")
                     and re.search(r"(?<![^\W_])" + re.escape(surname) + r"(?![^\W_])", low) is not None)
            is_dossier = p.parent.parent == base and p.stem == p.parent.name
            if is_cv or is_dossier or any(fnmatch.fnmatch(low, g) for g in ARTIFACT_NAMES):
                out.append(p)
    out += sorted((root / "coaching/coached-answers").glob("*.md"))
    return out


def sweep(root: Path, today: date, records_file: Path | None = None,
          extra_copies: list | None = None) -> dict:
    """Both scopes against the resolved records. Raises Unreadable on an empty scope, a
    sealed path in a scope, or unreadable records."""
    root = Path(root)
    records, errors = load(root, records_file)
    if errors:
        raise Unreadable("malformed records: " + "; ".join(errors[:5]))
    cur = current(records)
    if not cur:
        raise Unreadable("no fact records: nothing to check against")
    owner = owner_name(root)
    scopes = {"copies": copy_scope(root, extra_copies), "artifacts": artifact_scope(root, owner)}
    for name, paths in scopes.items():
        if not paths:
            raise Unreadable(f"scope {name} is empty")
        _guard_sealed(paths, root)
    report = {"today": today.isoformat(), "keys": sorted(cur), "scopes": {}}
    for name, paths in scopes.items():
        counted, held, would_block, unreadable = [], [], set(), []
        for p in paths:
            try:   # strict decode: a file judged over replaced bytes is not checked (Codex r2 F1)
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as e:
                unreadable.append(f"{p}: {e}")
                continue
            rel = os.path.relpath(p, root)
            aud = _audience(p)
            # Defects: a dated artifact is judged as at its own date (a form correct when it
            # was written is not a defect). Copies and coached answers are live documents,
            # judged as at today (Fable narrow 5.F1).
            live = name == "copies" or rel.replace(os.sep, "/").startswith(LIVE_ARTIFACTS)
            as_at = today if live else file_date(p)
            for h in judge_text(text, cur, path=rel, audience=aud, as_at=as_at, owner=owner):
                (counted if h["held"] is None else held).append(h)
            # Whole-artifact rule at write time: would the next edit of this file block?
            if any(h["held"] is None for h in judge_text(text, cur, path=rel, audience=aud,
                                                          as_at=today, owner=owner)):
                would_block.add(rel)
        report["scopes"][name] = {
            "files": len(paths), "unreadable": unreadable, "hits": counted,
            "held": held, "would_block_on_next_edit": sorted(would_block)}
        if unreadable:   # any unread file fails the run, not only an all-unread scope (Codex r1 F3)
            raise Unreadable(f"scope {name}: {len(unreadable)} of {len(paths)} file(s) could "
                             f"not be read; first: {unreadable[0]}")
    report["drift"] = any(s["hits"] for s in report["scopes"].values())
    return report


def brief(report: dict, keep: int = 10) -> dict:
    """A sweep report cut to counts plus the first `keep` counted hits per scope, for the
    nightly queue (the full report is the CLI's)."""
    out = {k: v for k, v in report.items() if k != "scopes"}
    out["scopes"] = {
        name: {"files": s["files"], "hits": len(s["hits"]), "held": len(s["held"]),
               "unreadable": len(s["unreadable"]),
               "would_block_on_next_edit": len(s["would_block_on_next_edit"]),
               "first_hits": [{k: h[k] for k in ("path", "line", "key", "kind")}
                              for h in s["hits"][:keep]]}
        for name, s in report.get("scopes", {}).items()}
    return out


COPY_LIST = "output/facts/copies.txt"   # gitignored: names real files outside the repo


def registered_copies(root: Path) -> list[str]:
    """The registered copy files (MEMORY.md, a memory-tier user file, the pipeline ...), one
    path per line in the main checkout's output/facts/copies.txt, `#` comments allowed, `~`
    expanded, relative paths taken from the root. The nightly sweep reads it so a stale copy
    outside the default scope is checked without anyone typing --copy (red team C F2, P0).
    Missing, unreadable or empty: Unreadable, never a silent clean."""
    try:
        import vault_paths
        main = vault_paths.main_checkout(Path(root).resolve())
    except Exception:  # noqa: BLE001
        main = Path(root).resolve()
    path = main / COPY_LIST
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as e:
        raise Unreadable(f"no registered copy list at {COPY_LIST}: {e}") from e
    out = [os.path.expanduser(l.split("#", 1)[0].strip()) for l in lines]
    out = [l for l in out if l]
    if not out:
        raise Unreadable(f"the registered copy list {COPY_LIST} names no file")
    return out


def nightly(root: Path, today: date, records_file: Path | None = None,
            short: bool = False) -> dict:
    """For the nightly scan: never raises. An unreadable or empty scope, or a missing copy
    list, is recorded as drift, in target_drift.nightly's shape. `short` returns brief()."""
    try:
        report = sweep(root, today, records_file, registered_copies(root))
        return brief(report) if short else report
    except Unreadable as e:
        return {"drift": True, "problems": [f"unreadable input: {e}"],
                "today": today.isoformat(), "error": str(e)}
    except Exception as e:  # noqa: BLE001 -- the nightly scan must still write its queue
        return {"drift": True, "problems": [f"fact sweep failed: {type(e).__name__}: {e}"],
                "today": today.isoformat(), "error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- set (the one writer)

class Refused(Exception):
    """set refuses: exit 1 for the record itself, exit 2 for where it would go."""

    def __init__(self, msg: str, code: int):
        super().__init__(msg)
        self.code = code


def _one_record(record: str) -> Record:
    """The single closed record on a single line, parsed; Refused(1) otherwise."""
    # Checked here, not left to scan_text: "<record>\nstray text" and "text <record>" each
    # parse as exactly one valid record, and the stray text would be written into the home.
    if "\n" in record or "\r" in record:
        raise Refused("the record must be one line", 1)
    line = record.strip()
    if not (RECORD_START.match(line) and line.endswith("-->")):
        raise Refused("the record must be one '<!-- fact: ... -->' comment and nothing else", 1)
    recs, errs = scan_text(line, "<record>")
    if errs:
        raise Refused(errs[0].replace("<record>:1: ", ""), 1)
    if len(recs) != 1:
        raise Refused(f"the record line holds {len(recs)} records, not 1", 1)
    return recs[0]


def set_record(root: Path, home: str, under: str, record: str, dry_run: bool = False) -> dict:
    """Validate `record` and write it under the one line of `home` containing `under`."""
    root = Path(root)
    new = _one_record(record)
    homes = home_paths(root)
    target = root / home
    if target.resolve() not in {p.resolve() for p in homes} or Path(home).is_absolute():
        raise Refused(f"{home} is not a home ({', '.join(HOME_GLOBS + HOME_FILES)})", 2)
    records, errors = load(root)          # guards the sealed paths of every home
    if errors:
        raise Refused(f"a home already holds a malformed record: {errors[0]}", 2)
    resolve([r for r in records if r.key == new.key] + [new])   # Conflict -> exit 1
    text = target.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if any(l.strip() == record.strip() for l in lines):
        return {"status": "unchanged", "home": home, "key": new.key}
    hits = [i for i, l in enumerate(lines) if under in FACT_COMMENT_RE.sub("", l)]
    if len(hits) != 1:
        where = "no line" if not hits else f"{len(hits)} lines ({', '.join(str(i + 1) for i in hits[:5])})"
        raise Refused(f"--under {under!r} must match exactly one line of {home}; it matches {where}", 2)
    at = hits[0] + 1
    while at < len(lines) and RECORD_START.match(lines[at].strip()):
        at += 1
    # The line the record goes after may be the file's last line, without a newline: the
    # anchor itself, or the last record under it (review 1748.F4).
    if not lines[at - 1].endswith("\n"):
        lines[at - 1] += "\n"
    lines.insert(at, "  " + record.strip() + "\n")
    out = {"status": "dry-run" if dry_run else "written", "home": home, "key": new.key,
           "line": at + 1}
    if not dry_run:
        tmp = target.with_name(f".{target.name}.facts-set.tmp")
        tmp.write_text("".join(lines), encoding="utf-8")
        os.replace(tmp, target.resolve())
    return out


# ---------------------------------------------------------------- CLI

def _cmd_get(args, root) -> int:
    records, errors = load(root, args.records)
    cands = [r for r in records if r.key == args.key]
    if errors:   # fail closed: a malformed record may be the one for this key
        print(f"ERROR: {len(errors)} malformed record(s); first: {errors[0]}", file=sys.stderr)
        return 2
    try:
        rec = resolve(cands)
    except Conflict as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if rec is None:
        where = args.records or "the homes (" + ", ".join(HOME_GLOBS + HOME_FILES) + ")"
        print(f"NO RECORD for {args.key}: absence here is not evidence the fact is false; "
              f"read {where} or ask the owner", file=sys.stderr)
        return 3
    value = rec.value(args.audience)
    if not value:
        print(f"NO RECORD for {args.key} in audience {args.audience!r}; forms held: "
              f"{', '.join(rec.forms)}", file=sys.stderr)
        return 3
    out = {"key": rec.key, "value": value, "audience": args.audience, "rule": rec.rule,
           "as_of": rec.as_of.isoformat(), "source": rec.source_kind,
           "home": f"{rec.path}:{rec.line}"}
    print(json.dumps(out, indent=2) if args.json else value)
    return 0


def _cmd_validate(args, root) -> int:
    records, errors = load(root, args.records)
    conflicts = []
    keys = {}
    for r in records:
        keys.setdefault(r.key, []).append(r)
    for k, v in keys.items():
        try:
            resolve(v)
        except Conflict as e:
            conflicts.append(str(e))
    print(json.dumps({"records": len(records), "keys": sorted(keys), "errors": errors,
                      "conflicts": conflicts}, indent=2))
    return 1 if errors or conflicts else 0


def _cmd_sweep(args, root) -> int:
    today = date.fromisoformat(args.today) if args.today else date.today()
    report = sweep(root, today, args.records, registered_copies(root) + args.copy)
    print(json.dumps(report, indent=2))
    return 1 if report["drift"] else 0


def _cmd_set(args, root) -> int:
    try:
        out = set_record(root, args.home, args.under, args.record, args.dry_run)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return e.code
    except Conflict as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


def _cmd_owner(args, root) -> int:
    prof = owner_profile(root)
    if not prof["location"]:
        print(f"NOTE: {LOCATION_MISSING}", file=sys.stderr)
    print(json.dumps(prof, indent=2, ensure_ascii=False))
    return 0


def _cmd_owner_literals(args, root) -> int:
    trees = tuple(args.tree) if args.tree else OWNER_TREES
    text = None
    if args.profile:
        _guard_sealed([args.profile], root)
        try:
            text = args.profile.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as e:
            raise Unreadable(f"--profile {args.profile}: {e}") from e
    rep = owner_literals(root, trees, profile_text=text)
    if not args.full:
        rep = {**rep, "hits": rep["hits"][:args.keep]}
    print(json.dumps(rep, indent=2))
    return 1 if rep["counted"] or rep["stale_allow"] else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--records", type=Path, help="read records from this file, not the homes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("key")
    g.add_argument("--audience")
    g.add_argument("--json", action="store_true")
    sub.add_parser("validate")
    s = sub.add_parser("sweep")
    s.add_argument("--today")
    s.add_argument("--copy", action="append", default=[],
                   help="an extra copy file to check (repeatable), in addition to the registered list")
    w = sub.add_parser("set", help="validate a record and write it under its field line")
    w.add_argument("--home", required=True, help="repo-relative home file")
    w.add_argument("--under", required=True, help="text of the one field line it goes under")
    w.add_argument("--record", required=True, help="the whole '<!-- fact: ... -->' line")
    w.add_argument("--dry-run", action="store_true")
    sub.add_parser("owner", help="the owner's CV header fields from data/profile.md, as JSON")
    o = sub.add_parser("owner-literals",
                       help="list the owner's identity literals in tracked public files")
    o.add_argument("--tree", action="append", default=[],
                   help="a tracked tree to check (repeatable); default tools/ and .claude/skills/")
    o.add_argument("--full", action="store_true", help="every hit, not the first --keep")
    o.add_argument("--keep", type=int, default=20)
    o.add_argument("--profile", type=Path,
                   help="read the owner's tokens from this profile, not <repo-root>/data/profile.md "
                        "(a worktree or a fresh clone has no data/)")
    args = ap.parse_args(argv)
    root = Path(args.repo_root).resolve()
    try:
        return {"get": _cmd_get, "validate": _cmd_validate, "sweep": _cmd_sweep,
                "set": _cmd_set, "owner-literals": _cmd_owner_literals,
                "owner": _cmd_owner}[args.cmd](args, root)
    except (Unreadable, Conflict, ValueError) as e:   # a conflict is an error (Fable F4); validate reports one as exit 1
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
