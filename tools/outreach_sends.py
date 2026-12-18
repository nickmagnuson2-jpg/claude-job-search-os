#!/usr/bin/env python3
"""outreach_sends.py - the ONE rule for "outreach sent". Read-only.

THE RULE (owner ruling Q281 a, 2026-12-17). A send is either:

  1. an outreach-log row whose Status says the message went out (SENT_STATUSES), or
  2. a data/networking.md entry whose type records that the user reached the contact,
     "(outbound)" or "(two-way)" (reply_classify.is_send), that no such row already
     stands for.

So a reply inside an existing thread and a text, logged only through /networking or
/remember, count as outreach sent. A row says Drafted, or an entry carries no direction,
when nothing is known to have gone out, and neither counts. A call, video or coffee entry is
a conversation, not a message, and does not count (Q303 a, 2026-12-18).

WHY ONE MODULE. Before this, three definitions of the same fact ran side by side: outreach-log
rows only (conversations_metric, outreach_metrics, outreach_pending, the reply split and the
monthly series), outreach-log plus networking (day_check, todo_daily_metrics, each with its
own matching), and networking outbound entries (reply_classify). On the live files they
disagreed on live data.
Every outreach metric now reads `sends()` or the two predicates below, and
tests/scripts/test_outreach_send_consistency.py fails if a tool keeps its own copy.

ONE ROW STANDS FOR ONE ENTRY. Each send row absorbs one networking send entry for each
person it names: the closest by date, at most one day apart, and of the same channel before
another. A second entry (a text after the email, a reply in the thread) is its own send.
Same company is company_key.same_company ("Acme" = "Acme Corp" = "Acme (BrandX)"); a blank
or placeholder company matches nothing, so a row or entry with none absorbs nothing and
stands as its own send (Q314 b). Same person means one name is the other plus more words ("Sam" and "Sam Example"), the rule
day_check used. The one-day reach is for rows typed with a date other than their entry's (5
skill-drafted sends on the live log): without it each would count twice.
Since 2026-12-17 the row is written from the networking entry it confirms
(draft_capture.write_outreach_row), with that entry's date, so new rows match on the day.

Candidate pairs are taken closest date first across all rows, so a same-day pair is never
stolen by an adjacent-day row. Residual: a row with no entry of its own on its day takes a
send to the same person on an adjacent day, so that send is not counted on its own.
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reply_classify import base_type, is_reply, is_send  # noqa: E402
from outreach_read import parse_rows  # noqa: E402
import company_key  # noqa: E402

# Outreach-log statuses that mean the message went out. "Drafted" is the one that did not; a
# status outside outreach_status.KNOWN_STATUSES is not a send either.
SENT_STATUSES = frozenset({"Sent", "Replied", "Delivered", "Bounced", "No reply",
                           "Delivery unknown", "Closed"})
SENT_STATES = frozenset(s.casefold() for s in SENT_STATUSES)

NETWORKING_SKILL = "networking"
# The status a networking-only send reads as: sent, and no reply recorded on the row. A
# reply is then found the way every reader finds one, from the networking entries.
NETWORKING_STATUS = "Sent"
# A two-way entry is the send and the reply in one (reply_classify.is_reply), so it reads as
# Replied; the readers need no later entry to see it (6.F1).
NETWORKING_REPLIED = "Replied"

_HEADING_RE = re.compile(r"^###\s+(?:\[ARCHIVED\]\s+)?(.+?)(?:\s+[—–-]\s+(.+?))?\s*$")
_ENTRY_RE = re.compile(r"^####\s+(\d{4}-\d{2}-\d{2})\s*\|\s*([^|]+?)\s*\|\s*(.*)$")
_SPLIT_RE = re.compile(r"\s*[+&,]\s*")
_VIA_RE = re.compile(r"\((?:via|through|cc)\b[^)]*\)", re.I)


# THE ONE STATUS CLASSIFIER (7.F3, 2026-12-18). A Status cell opens with a status word and may
# carry a note ("Sent 11:39 AM + resume attached", "Replied, call set", "No reply, closed"):
# hand-written rows on the live log do. Every reader asks canonical_status() what a cell means
# and compares the answer, never the raw cell. Aliases are the legacy spellings readers took.
_STATUS_WORDS = {
    "drafted": "Drafted", "sent": "Sent", "replied": "Replied", "reply": "Replied",
    "no reply": "No reply", "no_reply": "No reply", "noreply": "No reply",
    "bounced": "Bounced", "delivered": "Delivered", "delivery unknown": "Delivery unknown",
    "closed": "Closed",
}
_STATUS_RE = re.compile(r"(?:" + "|".join(sorted(map(re.escape, _STATUS_WORDS), key=len,
                                                reverse=True)) + r")(?![a-z])")


def canonical_status(cell: str | None) -> str | None:
    """The status a Status cell opens with, in its canonical spelling, or None when it opens
    with none ("Sentinel", "Scheduled", "Pending", empty). A note after it is ignored."""
    m = _STATUS_RE.match((cell or "").strip().casefold())
    return _STATUS_WORDS[m.group(0)] if m else None


def row_is_send(row: dict) -> bool:
    """True when an outreach-log row's Status says the message went out: a send status,
    alone or followed by a note. "Drafted", "Scheduled" and anything else are not."""
    return canonical_status(row.get("status")) in SENT_STATUSES


# Entry types that are a conversation, not a message (owner ruling Q303 a, 2026-12-18): only
# email, LinkedIn, thread replies and texts count as outreach sent.
CONVERSATION_TYPES = frozenset({"call", "phone", "video", "zoom", "meet", "coffee", "lunch",
                                "meeting", "interview", "in-person", "in person"})


def entry_is_send(kind: str | None) -> bool:
    """True when a networking entry's type records the user sending a message to the contact:
    outbound or two-way, and not a call, video, coffee or other live conversation."""
    return is_send(kind) and base_type(kind).casefold() not in CONVERSATION_TYPES


def same_person(a: str, b: str) -> bool:
    """Same person when one name is the other plus more words (the two logs spell a person
    "First" in one and "First Last" in the other)."""
    a, b = a.casefold().split(), b.casefold().split()
    if not a or not b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return long_[:len(short)] == short


def same_company(a: str, b: str) -> bool:
    """Same company by the repo's one company matcher (company_key.same_company): legal
    suffixes and a bracketed alias do not matter ("Acme" = "Acme Corp" = "Acme (BrandX)"),
    a descriptor word does ("Acme" != "Acme Labs"). A blank or placeholder ("—") company
    matches NOTHING, not even another blank: it is not a wildcard (3213.F1)."""
    return bool(company_id(a) and company_id(b)) and company_key.same_company(a or "", b or "")


def company_id(company: str) -> str:
    """The key a count of distinct companies uses ("" for a blank or placeholder)."""
    return company_key.main_key(company)


def contact_key(name: str, company: str) -> str:
    """The key the reply cross-reference joins a log row to a networking heading on: first
    name token plus the company key, so a surname suffix ("Lo" / "Lo-Smith") and a company
    spelling drift ("Acme" / "Acme Corp") still join, and a first name at another company
    does not. A blank company gives a key unique to that exact name: it joins no other
    contact (not a wildcard)."""
    toks = (name or "").strip().lower().lstrip("(").split()
    first = toks[0] if toks else ""
    comp = company_id(company)
    return f"{first}|{comp}" if comp else f"{first}|?{' '.join(toks)}"


def parse_contact_heading(line: str):
    """(name, company) for a networking "### Name — Company" heading line, else None. The
    one heading reader: the separator is an em dash, en dash or spaced hyphen."""
    m = _HEADING_RE.match(line)
    if not m:
        return None
    name = m.group(1).strip()
    return None if not name.strip("-:| ") else (name, (m.group(2) or "").strip())


def unsent_rows(outreach_text: str) -> list[dict]:
    """The outreach-log rows that are not sends (Drafted, Scheduled, unknown status): the
    rows a labeler reports as unlabeled. sends() holds every other row."""
    return [{**r, "source": "outreach-log"} for r in parse_rows(outreach_text)
            if not row_is_send(r)]


def recipients(cell: str) -> list[str]:
    """The people a Recipient cell names: "A + B" is two, "A (via C)" is one."""
    return [p.strip() for p in _SPLIT_RE.split(_VIA_RE.sub(" ", cell or "")) if p.strip()]


def networking_sends(networking_text: str) -> list[dict]:
    """Every networking entry that records a send, in file order, with the contact it sits
    under. Entries under no ### heading, or under a separator heading, belong to nobody and
    are skipped."""
    out, name, company = [], None, ""
    for line in networking_text.splitlines():
        heading = _HEADING_RE.match(line)
        entry = _ENTRY_RE.match(line)
        if line.startswith("## "):
            name = None
        elif heading:
            name, company = heading.group(1).strip(), (heading.group(2) or "").strip()
            if not name.strip("-:| "):   # a separator heading ("### ---") is nobody
                name = None
        elif entry and name and entry_is_send(entry.group(2)):
            out.append({"date": entry.group(1), "recipient": name, "company": company,
                        "channel": base_type(entry.group(2)), "subject": entry.group(3).strip(),
                        "skill": NETWORKING_SKILL,
                        "status": NETWORKING_REPLIED if is_reply(entry.group(2)) else NETWORKING_STATUS,
                        "source": "networking.md"})
    return out


def sends(outreach_text: str, networking_text: str) -> list[dict]:
    """Every send, outreach-log rows first (file order), then the networking entries no row
    stands for (file order). Each is a dict with date, skill, channel, recipient, company,
    subject, status and source ("outreach-log" or "networking.md")."""
    rows = [{**r, "source": "outreach-log"} for r in parse_rows(outreach_text)
            if row_is_send(r)]
    entries = networking_sends(networking_text)
    taken = [False] * len(entries)
    # Candidate (row, person, entry) pairs are taken in order of date gap, then channel
    # mismatch, then file order: a same-day pair is never stolen by an adjacent-day row.
    pairs = []
    for ri, r in enumerate(rows):
        day = _day(r["date"])
        if day is None:
            continue
        for pi, person in enumerate(recipients(r["recipient"])):
            for ei, e in enumerate(entries):
                gap = _gap(day, e["date"])
                if gap is not None and gap <= MAX_GAP_DAYS \
                        and same_person(person, e["recipient"]) \
                        and same_company(r.get("company", ""), e["company"]):
                    other_channel = e["channel"].casefold() != r["channel"].casefold()
                    pairs.append((gap, other_channel, ri, pi, ei))
    done = set()
    for gap, _, ri, pi, ei in sorted(pairs):
        if taken[ei] or (ri, pi) in done:
            continue
        taken[ei] = True
        done.add((ri, pi))
        r = rows[ri]
        # A two-way entry is the send and the reply in one: the row that absorbs it keeps
        # the reply (7.F1). A row already resolved (No reply, Closed...) stays.
        if entries[ei]["status"] == NETWORKING_REPLIED \
                and canonical_status(r["status"]) in ("Sent", "Delivered"):
            r["status"] = NETWORKING_REPLIED
    return rows + [e for i, e in enumerate(entries) if not taken[i]]


# How far apart a row and the entry it stands for may be dated (see the module docstring).
MAX_GAP_DAYS = 1


def _day(s: str):
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def _gap(day, other: str):
    d = _day(other)
    return None if d is None else abs((d - day).days)
