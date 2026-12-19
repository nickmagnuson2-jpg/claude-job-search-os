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
Every outreach metric and query reads `sends()`, and the helpers beside it (canonical_status,
same_contact, reply_index, networking_entries, person_ids). tests/scripts/test_outreach_consumers_run.py
RUNS each consumer on one fixture and compares what it reports with sends() and a hand count.

ONE ROW STANDS FOR ONE ENTRY. Each send row absorbs one networking send entry for each
person it names: the closest by date, at most one day apart, and of the same channel (a
different channel is never absorbed, even on the same day). A second entry (a text after the email, a reply in the thread) is its own send.
Same company is company_key.same_company ("Acme" = "Acme Corp" = "Acme (BrandX)"); a blank
or placeholder company matches nothing, so a row or entry with none absorbs nothing and
stands as its own send (Q314 b). Same person means one name is the other plus more words ("Sam" and "Sam Example"), the rule
day_check used. The one-day reach is for rows typed with a date other than their entry's (skill-drafted
sends whose logged date differs from their entry): without it each would count twice.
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
from reply_classify import base_type, entry_header, is_reply, is_send  # noqa: E402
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
    m = _STATUS_RE.match(" ".join((cell or "").casefold().split()))
    return _STATUS_WORDS[m.group(0)] if m else None


def row_is_send(row: dict) -> bool:
    """True when an outreach-log row's Status says the message went out: a send status,
    alone or followed by a note. "Drafted", "Scheduled" and anything else are not."""
    return canonical_status(row.get("status")) in SENT_STATUSES


# THE ONE VOCABULARY FOR A LIVE CONVERSATION (owner ruling Q303 a, 2026-12-18; one set, Q322 a).
# A live conversation is a real-time human exchange, not a message: only email, LinkedIn,
# thread replies and texts count as outreach sent. conversations_metric counts these types as
# conversations and day_check as calls; the send rule below refuses them. They read this set,
# so a type cannot be a conversation to one and a send to the other (Fable F1, 3rd repeat of
# the second-vocabulary shape). Normalization is casefold + strip.
LIVE = frozenset({
    "call", "video", "in-person", "in person", "coffee", "visit", "recruiter call",
    "call + text", "meeting", "onsite", "interview", "recruiter screen",
    "phone", "zoom", "meet", "lunch",
})


def entry_is_send(kind: str | None) -> bool:
    """True when a networking entry's type records the user sending a message to the contact:
    outbound or two-way, and not a live conversation (LIVE)."""
    return is_send(kind) and base_type(kind).casefold() not in LIVE


# Open = sent or drafted, with no reply recorded. Delivered is open: a receipt says the message
# arrived, not that anyone answered (MERGED item 4, 2026-11-27). The one gate outreach_pending
# and outreach_metrics share for letting a later networking reply upgrade a row (5.F1): a note
# on a send does not make it resolved. It reads canonical_status; there is no second status
# vocabulary (Fable F5).
OPEN_STATUSES = frozenset({"Drafted", "Sent", "Delivered"})


def is_unresolved_read(status: str | None) -> bool:
    """True when a Status cell opens with an open status ("Sent", "Sent 11:39 AM + resume")."""
    return canonical_status(status) in OPEN_STATUSES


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


def same_contact(name_a: str, company_a: str, name_b: str, company_b: str) -> bool:
    """The reply cross-reference join: the same first name token at the same company, so a
    surname suffix ("Lo" / "Lo-Smith") and a company spelling drift ("Acme" / "Acme Corp" /
    "Acme (BrandX)" / "BrandX") still join, and a first name at another company does not.
    A blank or placeholder company matches NOTHING, not even another blank (Q314 b, Q322 a):
    there is no key to look up, so no consumer can join on one."""
    fa = (name_a or "").strip().lower().lstrip("(").split()[:1]
    fb = (name_b or "").strip().lower().lstrip("(").split()[:1]
    return bool(fa) and fa == fb and same_company(company_a, company_b)


def person_ids(rows: list[dict]) -> list[int]:
    """One id per record, equal for records of the same contact (same_contact on recipient
    and company), so "distinct people" and "any reply to this person" group the same way the
    reply join does. A record with a blank company is its own person."""
    ids: list[int] = []
    for i, r in enumerate(rows):
        for j in range(i):
            if same_contact(r["recipient"], r["company"], rows[j]["recipient"], rows[j]["company"]):
                ids.append(ids[j])
                break
        else:
            ids.append(i)
    return ids


class ReplyIndex:
    """The recorded replies of networking.md (an inbound or two-way entry, reply_classify), by
    contact. Built by reply_index(); asked with latest()/dates(), which join on same_contact,
    so a contact with no company is never found."""

    def __init__(self, replies: list[tuple[str, str, date]]):
        self._replies = replies

    def __len__(self) -> int:
        return len(self._replies)

    def dates(self, name: str, company: str) -> list[date]:
        return sorted(d for n, c, d in self._replies if same_contact(name, company, n, c))

    def latest(self, name: str, company: str) -> date | None:
        found = self.dates(name, company)
        return found[-1] if found else None


def reply_index(networking_text: str) -> ReplyIndex:
    """Every recorded reply under a named contact (networking_entries), with a real date."""
    out = []
    for e in networking_entries(networking_text):
        d = _day(e["date"])
        if e["name"] and d is not None and is_reply(e["type"]):
            out.append((e["name"], e["company"], d))
    return ReplyIndex(out)


def unsent_rows(outreach_text: str) -> list[dict]:
    """The outreach-log rows that are not sends (Drafted, Scheduled, unknown status): the
    rows a labeler reports as unlabeled. sends() holds every other row."""
    return [{**r, "source": "outreach-log", "status_cell": r["status"]}
            for r in parse_rows(outreach_text) if not row_is_send(r)]


def recipients(cell: str) -> list[str]:
    """The people a Recipient cell names: "A + B" is two, "A (via C)" is one."""
    return [p.strip() for p in _SPLIT_RE.split(_VIA_RE.sub(" ", cell or "")) if p.strip()]


def networking_entries(networking_text: str) -> list[dict]:
    """Every "#### date | type | summary" entry of networking.md, in file order, with the
    contact it sits under (name, company). The ONE reader of the file: a "## " section heading
    or a separator heading ("### ---") ends a contact, so the entries after it belong to
    nobody (name None). Every consumer that reads entries reads this."""
    out, name, company = [], None, ""
    for line in networking_text.splitlines():
        heading = _HEADING_RE.match(line)
        entry = entry_header(line)
        if line.startswith("## "):
            name = None
        elif heading:
            name, company = heading.group(1).strip(), (heading.group(2) or "").strip()
            if not name.strip("-:| "):   # a separator heading ("### ---") is nobody
                name = None
        elif entry:
            out.append({"date": entry.group(1), "type": entry.group(2), "summary": entry.group(3).strip(),
                        "name": name, "company": company if name else ""})
    return out


def networking_sends(networking_text: str) -> list[dict]:
    """Every networking entry that records a send, in file order, with the contact it sits
    under. Entries under no ### heading, or under a separator heading, belong to nobody and
    are skipped."""
    return [{"date": e["date"], "recipient": e["name"], "company": e["company"],
             "channel": base_type(e["type"]), "subject": e["summary"],
             "skill": NETWORKING_SKILL,
             "status": NETWORKING_REPLIED if is_reply(e["type"]) else NETWORKING_STATUS,
             "source": "networking.md"}
            for e in networking_entries(networking_text)
            if e["name"] and entry_is_send(e["type"])]


def sends(outreach_text: str, networking_text: str) -> list[dict]:
    """Every send, outreach-log rows first (file order), then the networking entries no row
    stands for (file order). Each is a dict with date, skill, channel, recipient, company,
    subject, status and source ("outreach-log" or "networking.md")."""
    # status_cell keeps the Status cell as written: a row that absorbs a two-way entry reads
    # Replied in "status", and a writer (outreach_status) must still see what the file says.
    rows = [{**r, "source": "outreach-log", "status_cell": r["status"]}
            for r in parse_rows(outreach_text) if row_is_send(r)]
    entries = networking_sends(networking_text)
    taken = [False] * len(entries)
    # Candidate (row, person, entry) pairs are of one channel only: a text the same day as an
    # email is its own send. They are taken in order of date gap, then file order, so a
    # same-day pair is never stolen by an adjacent-day row.
    pairs = []
    for ri, r in enumerate(rows):
        day = _day(r["date"])
        if day is None:
            continue
        for pi, person in enumerate(recipients(r["recipient"])):
            for ei, e in enumerate(entries):
                gap = _gap(day, e["date"])
                if gap is not None and gap <= MAX_GAP_DAYS \
                        and e["channel"].casefold() == r["channel"].casefold() \
                        and same_person(person, e["recipient"]) \
                        and (same_company(r.get("company", ""), e["company"])
                             or _own_entry(r, person, e, gap)):
                    pairs.append((gap, ri, pi, ei))
    done = set()
    for gap, ri, pi, ei in sorted(pairs):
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


def _own_entry(row: dict, person: str, entry: dict, gap: int) -> bool:
    """The pair the tools' own writers leave for a contact with no roster company: a row
    written with company "—" (draft_capture) and an entry under a heading with no company
    (networking_write). Neither file carries the capture id, so the evidence is the strongest
    the files hold: both companies blank, the SAME full name (case and spacing aside), the
    SAME day and the SAME channel. This pairs a row with the entry it was written from; it is
    not company matching, and a blank company still matches nothing anywhere else (the reply
    join, people counts, an absorption without all four)."""
    return (not company_id(row.get("company", "")) and not company_id(entry["company"])
            and gap == 0
            and person.casefold().split() == entry["recipient"].casefold().split()
            and row["channel"].casefold() == entry["channel"].casefold())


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
