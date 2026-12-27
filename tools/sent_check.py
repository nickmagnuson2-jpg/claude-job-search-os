#!/usr/bin/env python3
"""sent_check.py - does one message in Gmail Sent hold what an entry stored when its draft was
opened? (page DP-121326-S7-1 v582 hash b244cac1, G74)

The match compares ONLY the values the entry's capture marker line holds in data/networking.md:
    <!-- capture ID to ADDR[,ADDR] subject-sha256 HASH at ISO-TIME -->
ADDR is the draft's TO (the roster Email when the draft was opened) and each CC; HASH is
sha256 of the subject with a leading Re:/Fwd: removed, case folded; ISO-TIME is the tool's own
clock, an AWARE UTC instant (3266.F2). It is compared with Gmail's internalDate as an instant,
never as local text. A stored time with no zone is unreadable and matches nothing.

A message matches only when ALL hold: it is labelled SENT and not DRAFT; every stored address
is among its To, Cc or Bcc; its internalDate is at or after ISO-TIME; no sent-proof or
retracted line already holds its id; and, for outcome unchanged with a stored hash, its subject
hashes the same. The match reads Gmail in metadata format only, through
sent_artifact_check.connect with persist off. body_difference is the one function that reads a
body: that of the ONE message already matched, for a draft confirmed as sent unchanged.

THE SEAM: the Gmail answer reaches this module only through the live connection or through the
`service` argument of match_sent, which only an in-process caller can set. No environment
variable, flag, fixture file or capture field supplies one.
"""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # importable as tools.sent_check too
import sent_artifact_check  # noqa: E402

TOOLS_DIR = Path(__file__).resolve().parent
RECIPIENT_HEADERS = ("To", "Cc", "Bcc")
_PREFIX = re.compile(r"^\s*((re|fwd?)\s*:\s*)+", re.I)


class GmailUnreadable(Exception):
    """Gmail could not be read: no token, failed refresh, network, missing library."""


def now_instant() -> str:
    """The tool's own clock as an aware UTC ISO instant, whatever TZ is set to."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_instant(text: str) -> datetime | None:
    """An ISO time WITH a zone as an aware instant; None for a time with none (unreadable)."""
    try:
        when = datetime.fromisoformat((text or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None and when.utcoffset() is not None else None


def subject_hash(subject: str) -> str:
    base = _PREFIX.sub("", subject or "").strip().casefold()
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def default_service():
    """The live Gmail service, read-only. Any failure of connect is gmail_unreadable."""
    try:
        return sent_artifact_check.connect(TOOLS_DIR, persist=False)
    except Exception as exc:
        raise GmailUnreadable(f"{type(exc).__name__}: {exc}") from exc


def _headers(msg: dict) -> list:
    return msg.get("payload", {}).get("headers", [])


def message_addresses(msg: dict) -> set[str]:
    raw = [h.get("value", "") for h in _headers(msg) if h.get("name") in RECIPIENT_HEADERS]
    return {a.strip().casefold() for _, a in getaddresses(raw) if a}


def message_subject(msg: dict) -> str:
    for h in _headers(msg):
        if h.get("name") == "Subject":
            return h.get("value", "")
    return ""


def _fetch(service, mid: str) -> dict:
    return service.users().messages().get(
        userId="me", id=mid, format="metadata",
        metadataHeaders=["To", "Cc", "Bcc", "Subject"]).execute()


def message_matches(msg: dict, addresses, instant: datetime, subject_sha: str | None,
                    outcome: str, claimed) -> bool:
    labels = set(msg.get("labelIds") or [])
    if "SENT" not in labels or "DRAFT" in labels or msg.get("id") in claimed:
        return False
    if not {a.casefold() for a in addresses} <= message_addresses(msg):
        return False
    try:
        sent_at = datetime.fromtimestamp(int(msg.get("internalDate", 0)) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return False
    if sent_at < instant:
        return False
    if outcome == "unchanged" and subject_sha and subject_hash(message_subject(msg)) != subject_sha:
        return False
    return True


# A link in Gmail's plain text: the shown text, then its target in angle brackets.
_LINK_TARGET = re.compile(r"\s*<(?:https?://|mailto:)[^>\s]*>", re.I)
# Where the owner's own text ends: the signature line, or the head of a forwarded message.
_OWN_TEXT_END = re.compile(r"\n(?:-- ?|-{5,} ?Forwarded message.*)\n")


def own_text(text: str) -> str:
    """The text the owner wrote in one sent message: no quoted thread, no signature, and
    nothing of a message it forwards."""
    text = "\n" + text.replace("\r\n", "\n") + "\n"
    return sent_artifact_check.strip_plain_quote(_OWN_TEXT_END.split(text, maxsplit=1)[0]).strip()


def comparable_words(text: str) -> list[str]:
    """The words two texts are compared by: line breaks and link targets do not count."""
    return _LINK_TARGET.sub("", text).split()


def body_difference(message_id: str, draft_body: str, service=None) -> tuple[str, str]:
    """("same", ""), ("differs", the sent text) or ("not_compared", why), for one message in
    Gmail Sent against the draft. Writes nothing."""
    import gmail_fetch
    try:
        svc = service if service is not None else default_service()
        msg = svc.users().messages().get(userId="me", id=message_id, format="full").execute()
        sent = own_text(gmail_fetch.extract_plain_text(
            gmail_fetch._get_all_mime_parts(msg.get("payload", {}))))
    except Exception as exc:
        return "not_compared", f"the message could not be read ({type(exc).__name__})"
    if not sent:
        return "not_compared", "the message has no readable text"
    if comparable_words(sent) == comparable_words(own_text(draft_body)):
        return "same", ""
    return "differs", sent


def match_sent(addresses, at: str, *, subject_sha: str | None = None, outcome: str = "unchanged",
               message_id: str | None = None, claimed=frozenset(), service=None) -> dict:
    """{"result": "found", "id", "addresses"} or {"result": no_match|ambiguous|gmail_unreadable}.

    `addresses`: the stored TO then each stored CC. `at`: the marker's ISO-TIME. Writes
    nothing. Without `message_id` it searches Sent for the first address after the marker."""
    instant = parse_instant(at)
    if instant is None or not addresses:
        return {"result": "no_match", "why": "stored time unreadable" if instant is None
                else "no stored address"}
    try:
        svc = service if service is not None else default_service()
        if message_id:
            ids = [message_id]
        else:
            since = (instant - timedelta(days=1)).date().isoformat()
            ids = sent_artifact_check.list_sent_ids(svc, since,
                                                    extra_query=f"to:{addresses[0]}")
        found = []
        for mid in ids:
            msg = _fetch(svc, mid)
            msg.setdefault("id", mid)
            if message_matches(msg, addresses, instant, subject_sha, outcome, claimed):
                found.append(msg)
    except GmailUnreadable:
        return {"result": "gmail_unreadable"}
    except Exception:
        return {"result": "gmail_unreadable"}
    if not found:
        return {"result": "no_match"}
    if len(found) > 1:
        return {"result": "ambiguous", "ids": [m["id"] for m in found]}
    msg = found[0]
    stored = {a.casefold() for a in addresses}
    matched = sorted(a for a in message_addresses(msg) if a in stored)
    return {"result": "found", "id": msg["id"], "addresses": matched,
            "date": datetime.fromtimestamp(int(msg["internalDate"]) / 1000,
                                           timezone.utc).replace(microsecond=0).isoformat()}
