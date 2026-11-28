#!/usr/bin/env python3
"""reply_classify.py - the ONE rule for "did the contact reply?" in a networking entry.

The rule (owner ruling, 2026-10-30): the direction is recorded when an interaction is logged, never
read from the summary. `networking_write.py log --direction in|out|both|none` and the
/remember ask store it in the interaction type:

    "<type> (inbound)"   the contact reached the user    -> 'reply'
    "<type> (outbound)"  the user reached the contact    -> 'send'
    "<type> (two-way)"   both, in one note           -> 'both' (a reply AND a send)
    "<type>"             neither, or not recorded    -> None

Two-way (owner ruling, 2026-10-30 13:42): one note can record a message each way ("Sent a nudge;
Sam replied"). A single label would drop one of them for good, so it counts as both.

The bare legacy type "inbound" also reads as inbound. Nothing else counts, and the summary
is not an argument, so no caller can make it count.

Used by:
  - tools/networking_write.py `log`: writes the caller's --direction with with_direction().
    It flips the outreach-log row to Replied on --direction in or both, and refuses a
    reply that open_reply() says may already be logged.
  - tools/remember_apply.py `contact_note`: the same, from the direction /remember asked for.
  - tools/day_check.py: counts replies and sends from data/networking.md.
  - tools/conversations_metric.py, tools/todo_daily_metrics.py: base_type() for the channel.

No other tool may keep its own copy of these rules
(tests/scripts/test_reply_classification_consistency.py enforces that).

History. Until 2026-10-30 this module read the summary: five rules of structured English
("Sam replied", "INBOUND 9:12", "Follow-up #1 SENT", ...). Every review round found one more
phrasing those rules got wrong, so the rules never converged. They were replaced by the
recorded field, after a one-off backfill (applied 2026-11-02, retired 2026-11-04; in git at
162260f9:tools/networking_direction_backfill.py) labelled every existing entry with the
verdict the old rules gave it. No reply or send verdict was lost; replies that also
recorded a message from the user became two-way, so they count as a send too. The old rules are in git at
dfccc00:tools/reply_classify.py, which is also the classifier the backfill read.
"""
from __future__ import annotations

import re

DIRECTION_SUFFIX = {"in": " (inbound)", "out": " (outbound)", "both": " (two-way)"}
_SUFFIX_RE = re.compile(r"\s*\((inbound|outbound|two-way)\)\s*$", re.IGNORECASE)
_FROM_SUFFIX = {"inbound": "in", "outbound": "out", "two-way": "both"}
_VERDICT = {"in": "reply", "out": "send", "both": "both"}
# What day_check counts: a two-way entry is one of each.
REPLY_VERDICTS = frozenset({"reply", "both"})
SEND_VERDICTS = frozenset({"send", "both"})


def direction(kind: str | None) -> str | None:
    """-> 'in' | 'out' | 'both' | None, from the type's suffix (or the bare legacy type
    "inbound")."""
    k = (kind or "").strip()
    if k.casefold() == "inbound":
        return "in"
    m = _SUFFIX_RE.search(k)
    if not m:
        return None
    return _FROM_SUFFIX[m.group(1).casefold()]


def base_type(kind: str | None) -> str:
    """The type without its direction suffix: "email (inbound)" -> "email"."""
    return _SUFFIX_RE.sub("", (kind or "").strip())


def with_direction(kind: str, d: str) -> str:
    """The type to write for direction d ('in' | 'out' | 'both' | 'none'). Raises ValueError
    when the type already says a different direction."""
    if d not in ("in", "out", "both", "none"):
        raise ValueError(f"direction must be in, out, both or none, not {d!r}")
    have = direction(kind)
    if have is not None:
        if have != d:
            raise ValueError(f"type {kind!r} is already marked {have!r}, so it cannot be {d!r}")
        return kind
    return kind if d == "none" else kind + DIRECTION_SUFFIX[d]


def classify(kind: str | None) -> str | None:
    """-> 'reply' | 'send' | 'both' | None for one interaction, from its type alone."""
    return _VERDICT.get(direction(kind))


def is_reply(kind: str | None) -> bool:
    """True only when the type records that the contact reached the user (inbound or two-way)."""
    return classify(kind) in REPLY_VERDICTS


def is_send(kind: str | None) -> bool:
    """True only when the type records that the user reached the contact (outbound or two-way)."""
    return classify(kind) in SEND_VERDICTS


_ENTRY_RE = re.compile(r"^####\s+(\d{4}-\d{2}-\d{2})\s*\|\s*([^|]+?)\s*\|\s*(.*)$")


_HEADING_RE = re.compile(r"^###\s+(?:\[ARCHIVED\]\s+)?(.+?)(?:\s+[—–]|$)")


def contact_line_indices(lines: list[str], name: str) -> list[int]:
    """The index of every line in every ### section for `name`, archived ([ARCHIVED]) or
    not. A contact removed and re-added has two sections; an entry in either belongs to
    them. networking_write.py `mark-sent` uses the indices to rewrite one entry in place."""
    want, out, inside = name.strip().lower(), [], False
    for i, line in enumerate(lines):
        if line.startswith("## ") or line.startswith("### "):
            m = _HEADING_RE.match(line) if line.startswith("### ") else None
            inside = bool(m) and m.group(1).strip().lower() == want
            continue
        if inside:
            out.append(i)
    return out


def contact_lines(lines: list[str], name: str) -> list[str]:
    """Every line in every ### section for `name` (see contact_line_indices)."""
    return [lines[i] for i in contact_line_indices(lines, name)]


def entry_header(line: str):
    """The re.Match of an interaction heading `#### <date> | <type> | <summary>`, or None.
    Groups: 1 date, 2 type, 3 summary."""
    return _ENTRY_RE.match(line)


def open_reply(section_lines: list[str]) -> tuple[str, str, str] | None:
    """The contact's newest entry that records a direction, when it holds a reply with no
    outbound entry after it: (date, type, summary). A two-way entry holds a reply too, so it
    leaves the reply open (2026-11-02 review: /follow-up could log that reply again against an
    older outreach row). None when the newest such entry is outbound, or none records one.

    Why (2026-11-02): one reply was being logged twice, once by /follow-up and again by
    /networking or /remember, or by a second /follow-up run, and day_check counted it twice.
    A second reply from the same contact with no message from the user in between is usually that
    same reply, so both writers refuse it unless the caller says it is a new one.

    "Newest" is the latest date; on the same date, the entry nearer the top of the section,
    because both writers insert newest first.
    """
    best = None
    for i, line in enumerate(section_lines):
        m = _ENTRY_RE.match(line)
        if not m or direction(m.group(2)) is None:
            continue
        key = (m.group(1), -i)
        if best is None or key > best[0]:
            best = (key, m)
    if best is None:
        return None
    m = best[1]
    if classify(m.group(2)) not in REPLY_VERDICTS:
        return None
    return (m.group(1), m.group(2), m.group(3))
