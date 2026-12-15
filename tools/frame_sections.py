#!/usr/bin/env python3
"""frame_sections.py - the swarm sections a frame.yaml opens, for launch_swarm.py --frame.

WHY. On a recent multi-day analysis exercise, frame work that nobody owned stayed open until delivery:
stale slide references, and F14 and F8b reported CANNOT_RUN to the end (analysis-method.md
codify-proposal evidence, 2026-12-14). The launcher could start sections only from a hand-written
brief. Frame mode derives them from the frame itself.

THE DESIGN (owner rulings, data/workstreams/analysis-method.md 2026-12-14 14:46, items 1-3):
  * every FAIL of tools/check_frame_integrity.py is a section;
  * a CANNOT_RUN is a section only when CHECKS below marks it closable by a session; an
    event-gated one (it waits on a lock, a prior version or a delivery) prints as waiting;
  * a data_request owned by claude is a section; one owned by anyone else prints as waiting on
    that owner; a question goes to the decision queue; an assumption opens nothing.
A CANNOT_RUN missing from CHECKS refuses, so a new checker rule cannot fall through silently.

CUT SURFACES. A section's surfaces are the slide ids of the elements its check names. The deck is
one rendered file, so no section owns it: a surface that names a deck path (the frame's `deck`, a
path with a folder, or a deck-file suffix) refuses. At most one section per run touches the deck
(only F15 does: it reads the deck through the checker's --deck and writes no deck file).

ONE DEFINITION. CHECKS is the only copy of the closable table; tests/scripts/test_frame_sections.py
refuses a second literal naming the closable ids together anywhere in tools/. The checker
(tools/check_frame_integrity.py) is imported read-only and not edited here.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_frame_integrity as cfi  # noqa: E402  the checker's own run, read-only


@dataclass(frozen=True)
class CheckRule:
    kind: str            # "closable" (a session can close it) or "event" (waits on an event)
    reason: str          # why, in one line
    task: str = ""       # what a closing session does (closable only)
    touches_deck: bool = False


_FRAME_WRITE = ("change the frame only through `PYTHONIOENCODING=utf-8 python3 tools/frame_write.py "
                "patch --frame <frame> --expect-version <N> --json <file>`")

CHECKS = {
    "F8b": CheckRule("closable", "d1.metric_roles was never declared; a session can declare it from the "
                     "problem statement", f"Declare d1.metric_roles from the problem statement; {_FRAME_WRITE}."),
    "F14": CheckRule("closable", "the frame has no scripts block; a session can disposition every script "
                     "beside the frame", f"Write the scripts block, one disposition per script beside the "
                     f"frame (`scripts: {{}}` when there are none); {_FRAME_WRITE}."),
    "F15": CheckRule("closable", "F15 needs the rendered deck; a session can run the checker with --deck",
                     "Run `PYTHONIOENCODING=utf-8 python3 tools/check_frame_integrity.py <frame> --deck <deck> "
                     "--json`; this section reads the deck and writes no deck file; record each number the deck prints that no "
                     f"cited fact carries; {_FRAME_WRITE}.", touches_deck=True),
    "F1a": CheckRule("closable", "the frame declares no elements; a session can write the element set",
                     f"Write the frame's elements, each with a measure; {_FRAME_WRITE}."),
    "F1b": CheckRule("closable", "no element declares its surfaces, or the frame is below schema v3; a "
                     "session can declare name_surface and measure_surface",
                     f"Declare name_surface and measure_surface on every element (schema v3 or later); "
                     f"{_FRAME_WRITE}."),
    "F2a": CheckRule("closable", "the frame has no elements or no facts block; a session can write the one "
                     "that is missing", f"Write the missing elements or facts block, every element citing "
                     f"facts in `because`; {_FRAME_WRITE}."),
    "F3": CheckRule("closable", "no element declares its inputs; a session can declare them",
                    f"Declare each element's inputs; {_FRAME_WRITE}."),
    "F8a": CheckRule("closable", "the frame has no elements or no facts block; a session can write the one "
                     "that is missing", f"Write the missing elements or facts block; {_FRAME_WRITE}."),
    "F10struct": CheckRule("closable", "the frame has no unknowns block; a session can write it",
                           f"Write the unknowns block, one disposition per open unknown; {_FRAME_WRITE}."),
    "F12": CheckRule("closable", "the frame has no recommendation block; a session can write it",
                     f"Write the recommendation with its confidence and next action; {_FRAME_WRITE}."),
    "F2b": CheckRule("event", "needs version history (first_seen stamps that differ); runs once a later "
                     "version of the frame exists"),
    "F9": CheckRule("event", "needs a prior locked version of the frame; runs after a second lock"),
    "F13": CheckRule("event", "needs the frame locked or a delivery recorded"),
    "F16": CheckRule("event", "needs a delivery record; runs once the artifact has gone out"),
}

CLAUDE_OWNER = "claude"
DECK_SUFFIXES = {".html", ".htm", ".pdf", ".pptx", ".ppt", ".key", ".odp"}
STATES = {cfi.PASS, cfi.FAIL, cfi.CANNOT_RUN}
# One non-nested bracketed literal: the unit the one-definition test scans tools/ with.
LITERAL_RE = re.compile(r"[\[{(][^\[\]{}()]*[\]})]")


@dataclass
class DerivedSection:
    id: str
    source: str          # the check id, or the unknown's id
    kind: str            # "fail", "closable" or "data_request"
    title: str
    task: str
    touches_deck: bool = False
    surfaces: list = field(default_factory=list)


@dataclass
class Waiting:
    rule: str
    reason: str


@dataclass
class Unknown:
    id: str
    text: str
    owner: str


@dataclass
class Derivation:
    sections: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    owner_requests: list = field(default_factory=list)
    assumptions: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    results: list = field(default_factory=list)


def is_deck_path(surface: str, deck: str | None) -> bool:
    """True when a surface names a file rather than a slide id."""
    s = str(surface).strip()
    if deck and s == str(deck).strip():
        return True
    return "/" in s or Path(s).suffix.lower() in DECK_SUFFIXES


def _unknowns(frame: dict) -> list:
    u = frame.get("unknowns") or {}
    if isinstance(u, dict):
        return [(str(k), v) for k, v in u.items() if isinstance(v, dict)]
    if isinstance(u, list):
        return [(str(v.get("id") or f"unknown-{i + 1}"), v) for i, v in enumerate(u) if isinstance(v, dict)]
    return []


def _surfaces(frame: dict, offenders: list) -> list:
    """The surfaces of every element an offender line names, in element order, without repeats."""
    text = "\n".join(str(o) for o in offenders or [])
    out = []
    for el in frame.get("elements") or []:
        if not isinstance(el, dict) or not el.get("id"):
            continue
        if not re.search(rf"(?<![\w-]){re.escape(str(el['id']))}(?![\w-])", text):
            continue
        for key in ("name_surface", "measure_surface"):
            if el.get(key):
                out.append(str(el[key]))
        out += [str(x) for x in el.get("also_printed_on") or []]
    return list(dict.fromkeys(out))


def derive(frame: dict, results: list, deck_sections_launched: int = 0) -> Derivation:
    """The sections, waiting checks and unknowns a frame opens, from the checker's results."""
    d = Derivation(results=list(results))
    opened = []
    for r in results:
        rule, state = r.get("rule"), r.get("state")
        rule_entry = CHECKS.get(rule)
        if state not in STATES:
            d.problems.append(f"{rule}: state {state!r} is not one the checker emits")
        elif state == cfi.FAIL:
            # The table's tasks close a CANNOT_RUN (write a missing block); a FAIL needs its own
            # fix, so it gets the generic task with the checker's detail. Only the deck-reading
            # rule keeps its table task, which carries the reads-the-deck-writes-no-deck limit.
            task = (rule_entry.task if rule_entry and rule_entry.touches_deck else
                    f"Fix the frame so {rule} passes: {r.get('detail', '')}; {_FRAME_WRITE}.")
            opened.append(("fail", rule, f"{rule} FAIL", task,
                           bool(rule_entry and rule_entry.touches_deck), _surfaces(frame, r.get("offenders"))))
        elif state == cfi.CANNOT_RUN:
            if rule_entry is None:
                d.problems.append(f"{rule}: CANNOT_RUN, and {rule} is not in the closable table "
                                  f"(tools/frame_sections.py CHECKS); add it as closable or event")
            elif rule_entry.kind == "closable":
                opened.append(("closable", rule, f"{rule} CANNOT_RUN, closable", rule_entry.task,
                               rule_entry.touches_deck, _surfaces(frame, r.get("offenders"))))
            else:
                d.waiting.append(Waiting(rule, rule_entry.reason))
    for uid, u in _unknowns(frame):
        disp = str(u.get("disposition") or "").strip()
        owner = str(u.get("owner") or "").strip()
        item = Unknown(uid, str(u.get("text") or ""), owner)
        if disp == "data_request":
            if owner.lower() == CLAUDE_OWNER:
                opened.append(("data_request", uid, f"data request {uid}",
                               f"Get the data the request names: {item.text}. Record what you found; "
                               f"{_FRAME_WRITE}.", False, []))
            else:
                d.owner_requests.append(item)
        elif disp == "question":
            d.questions.append(item)
        elif disp == "assumption":
            d.assumptions.append(item)
    deck = frame.get("deck")
    for n, (kind, src, title, task, touches, surfaces) in enumerate(opened, start=1):
        s = DerivedSection(f"S{n}", src, kind, title, task, touches, surfaces)
        d.sections.append(s)
        for sf in surfaces:
            if is_deck_path(sf, deck):
                d.problems.append(f"{s.id} ({src}): cut surface {sf!r} names a deck path; a surface is a "
                                  f"slide id, and no section owns the deck file")
    touching = [s.id for s in d.sections if s.touches_deck]
    if len(touching) + (deck_sections_launched if touching else 0) > 1:
        d.problems.append(f"one deck-touching section per run: this launch has {len(touching)} "
                          f"({', '.join(touching)}) and the run already launched {deck_sections_launched}")
    return d


def derive_file(path: Path, deck_sections_launched: int = 0,
                schema: Path | None = None) -> Derivation:
    """Run the checker on the frame at `path` and derive from its results (no --deck, no --prior)."""
    path = Path(path)
    try:
        frame = cfi.load_yaml(path)
    except Exception as exc:
        return Derivation(problems=[f"cannot read {path}: {exc}"])
    if not isinstance(frame, dict):
        return Derivation(problems=[f"{path} is not a mapping"])
    schema_path = schema or Path(__file__).resolve().parents[1] / cfi.DEFAULT_SCHEMA
    try:
        sch = cfi.load_yaml(schema_path)
    except Exception as exc:
        return Derivation(problems=[f"cannot read the frame schema {schema_path}: {exc}"])
    structural = cfi.validate_structure(frame, sch)
    results = [r.as_dict() for r in cfi.run_checks(frame, None, frame_path=path, deck_path=None)]
    d = derive(frame, results, deck_sections_launched)
    d.problems = [f"structural error in the frame: {e}" for e in structural] + d.problems
    return d
