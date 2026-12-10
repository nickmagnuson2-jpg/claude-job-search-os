#!/usr/bin/env python3
"""role_queue_read.py - read the career-scan role queue for /standup.

THE DRAIN. From 2026-08-11 to 2026-09-02 the career scanner ran daily, scored ~30
roles a night, and wrote them to data/inbox.md -- which nothing read. /standup's
"Career-scan matches" section globbed the inbox/ DIRECTORY for `*career-scan*` files
that have never existed, so the section was permanently empty. The producer was
healthy and the consumer pointed somewhere else. This tool is the consumer.

Reads the queue written by career_scanner.scanner.write_role_queue. The path comes
from scanner.role_queue_path() rather than being re-declared here, so producer and
consumer cannot drift apart. Pinned by tests/scripts/test_role_queue_path_contract.py.

Degrades gracefully by design: /standup must never fail on this. A missing queue
reports `exists: false` with a reason rather than raising, and a stale queue is
reported as stale rather than presented as today's news.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tools.career_scanner.scanner import (  # noqa: E402
    _queue_lock, cut_list_problem, read_pending, role_queue_path, read_queue_payload,
    write_queue_payload, PENDING_WARN_AT)
from tools.career_scanner.dedup import role_key  # noqa: E402
from tools.career_scanner.scorer import fit_overlay_warning  # noqa: E402  (one warning text, 115.F3)

# A daily job that has not produced a queue in this long is not "quiet", it is broken.
STALE_AFTER_HOURS = 36


# What /standup actually renders. The queue stores the whole posting, including
# description_plain, which runs to several thousand characters per role; emitting all
# of it puts tens of kilobytes of job-description prose into the briefing for no gain.
# The full record stays in the queue file for /apply to use.
SUMMARY_FIELDS = ("title", "company", "location", "url", "apply_url",
                  "score", "published_at", "first_seen", "previously_closed", "history",
                  "family_match", "posted_pay", "board_slug")

# A row written before S2's research job (swarm 120926b) has no `source`: every such row
# came from the nightly career scan. The daily table (tools/role_decision_write.py) shows
# each row's source, so the reader fills it rather than leaving a blank cell (2703.F5).
DEFAULT_SOURCE = "career-scan"


def _summarise(role: dict) -> dict:
    out = {k: role[k] for k in SUMMARY_FIELDS if k in role}
    out["source"] = role.get("source") or DEFAULT_SOURCE
    sec = role.get("secondary_locations")
    out["secondary_locations"] = [x for x in sec if isinstance(x, str)] \
        if isinstance(sec, list) else []
    out["role_key"] = role_key(role)
    return out


def read_queue(repo_root: Path, top: int = 5, all_rows: bool = False) -> dict:
    """all_rows returns every pending row (the daily table); otherwise the top `top`."""
    path = role_queue_path(repo_root)
    if not path.is_file():
        return {"exists": False, "reason": f"no queue at {path}; has the scan run?",
                "new_count": None, "roles": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"exists": False, "reason": f"unreadable queue: {exc}",
                "new_count": None, "roles": []}
    # A valid JSON list, string, number or null parses fine and then raises
    # AttributeError on the first .get() below. Treat a wrong-shaped queue as
    # unreadable rather than crashing /standup.
    if not isinstance(payload, dict):
        return {"exists": False,
                "reason": f"unreadable queue: top level is {type(payload).__name__}, "
                          f"expected an object",
                "new_count": None, "roles": []}
    # A queue missing the fields that carry the scan's own verdict is not a scan that
    # found nothing -- it is a scan whose result cannot be read. `{}` parsed as a clean
    # `0 new, 0 failures` before 2026-09-02, which is the false zero one layer up.
    missing = [k for k in ("scanned_at", "new", "fetch_failures") if k not in payload]
    if missing:
        return {"exists": False,
                "reason": f"queue is missing {', '.join(missing)}; it cannot be "
                          f"trusted to say the scan found nothing",
                "new_count": None, "roles": []}
    # A present-but-unusable timestamp is worse than a missing one: `null` crashed
    # fromisoformat, and an empty string silently read as "never stale", so a queue
    # frozen since May would render as this morning's news.
    if not isinstance(payload.get("scanned_at"), str) or not payload["scanned_at"]:
        return {"exists": False,
                "reason": "queue has no usable scanned_at; its age cannot be checked",
                "new_count": None, "roles": []}

    # scanned_at is guaranteed a non-empty string by the schema checks above, so this
    # needs no truthiness guard -- only a parse guard for a malformed one.
    stale_hours = None
    scanned_at = payload["scanned_at"]
    try:
        ts = datetime.fromisoformat(scanned_at)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        stale_hours = round(
            (datetime.now(timezone.utc) - ts).total_seconds() / 3600, 1)
    except ValueError:
        stale_hours = None

    new = payload.get("new", [])
    if not isinstance(new, list):
        new = []
    new = [r for r in new if isinstance(r, dict)]
    # The user's stated ordering, 2026-09-02: "ranked by fit, and then secondarily by when
    # they were published." Score first, recency as the tiebreaker. Sorting by date
    # alone floated a 3/10 SEO role above every in-lane role on the first live run.
    # On stale goals (target-drift-1106) no score is trusted, including scores pending rows
    # kept from earlier scans: ordering by them, with an unscored role as 0, put tonight's
    # roles below every leftover (Codex F3 / Grok F1, review r1). Posting date alone,
    # The user's secondary key, is the order then, and `order` says so.
    if payload.get("goals_stale") is True:
        order = "posting date (else first seen), newest first (goals.md stale: not ranked by fit)"
        # An undated posting (generic boards write none) sorts by the day the scan first
        # saw it, so tonight's undated roles do not sink below dated leftovers (Grok F1, r2).
        new.sort(key=lambda r: r.get("published_at") or r.get("first_seen") or "", reverse=True)
    else:
        # A row a stale scan left unscored is never rescored, and as 0 it sank below every
        # scored leftover once goals were fresh again (Grok F3, review r3). Unranked rows
        # come first, newest first, then the ranked ones.
        order = ("unranked first (scored while goals.md was stale), then score, then posting date"
                 if any(r.get("score") is None for r in new) else "score, then posting date")
        new.sort(key=lambda r: (r.get("score") is None, r.get("score") or 0,
                                r.get("published_at") or r.get("first_seen") or ""),
                 reverse=True)

    shown = new if all_rows else new[:top]

    # A corrupt cut list reads as unavailable (count None), never as a smaller count.
    # An absent list is an old queue: 0 cuts, no error.
    cut_error = cut_list_problem(payload) if "cut_at_fetch" in payload else None
    cuts = None if cut_error else (payload.get("cut_at_fetch") or [])
    return {
        "exists": True,
        "scanned_at": scanned_at,
        "stale_hours": stale_hours,
        "is_stale": stale_hours is not None and stale_hours > STALE_AFTER_HOURS,
        # From the sanitized list, never from the stored count: a stored count that
        # disagrees with the list would claim pending work while returning no roles,
        # or claim zero while returning some.
        "new_count": len(new),
        "standing_count": payload.get("standing_count"),
        # Surfaced so a scan that examined nothing cannot read as a scan that found
        # nothing -- the false-zero defect.
        "fetch_failures": payload.get("fetch_failures", 0),
        "fetch_failure_detail": payload.get("fetch_failure_detail", []),
        "pending_overflow": bool(payload.get("pending_overflow")),
        # Roles this scan's title filters and location gate dropped at fetch. The full
        # list, each with its reason, is in the queue file (scan-drops-1106).
        "cut_at_fetch_count": None if cuts is None else len(cuts),
        "cut_at_fetch_by_reason": None if cuts is None else dict(
            Counter(c.get("reason", "") for c in cuts)),
        "cut_at_fetch_error": cut_error,
        # Exact repeats of postings the user passed on, held back WITH their labels (Grok F6).
        "skipped_repeats": [r for r in (payload.get("skipped_repeats") or []) if isinstance(r, dict)],
        # The target-drift report and goals.md staleness from THIS scan (target-drift-1106);
        # None on a queue written before that branch.
        "target_drift": payload["target_drift"] if isinstance(payload.get("target_drift"), dict) else None,
        "goals_stale": payload.get("goals_stale"),
        # "no location filter set ..." when the scan ran with no data/location.yaml, the
        # policy path when one was used, the error when it was unusable; None on a queue
        # written before the key existed (review r2 1353, P0 R2-B).
        "location_filter": payload.get("location_filter"),
        # 115.F3: "unusable: ..." means this scan ranked without the revealed-fit overlay.
        # None on a queue written before the key existed; no warning is invented then.
        "fit_overlay": payload.get("fit_overlay"),
        "fit_overlay_warning": fit_overlay_warning(payload.get("fit_overlay")),
        "order": order,
        "roles": [_summarise(r) for r in shown],
        # The reader acknowledges BY KEY, never by count. Acking "the top 5" would
        # silently consume whatever a scan inserted between the read and the ack.
        "ack_keys": [role_key(r) for r in shown],
    }


def acknowledge(repo_root: Path, keys: list[str] | None = None) -> dict:
    """Clear acknowledged roles from the pending log. THE ONLY consuming operation.

    Reading does not consume: if /standup dies mid-render the roles must still be
    there tomorrow. Only an explicit ack -- issued after the roles have actually been
    put in front of the user -- removes them.

    Args:
        keys: role_key values to clear, normally the `ack_keys` from the read that
            rendered them. None clears the entire pending log; use it only when the
            whole log was rendered, because anything a concurrent scan appended in the
            meantime is cleared unread.

    Returns:
        {"acknowledged": N, "remaining": M}. A missing queue acks nothing and does not
        raise -- /standup must never fail on this.
    """
    # Under the same lock the writer takes: ack is a read-modify-write on the same
    # file, and an unlocked one would drop roles a concurrent scan had just appended.
    with _queue_lock(repo_root):
        payload = read_queue_payload(repo_root)
        if not payload:
            return {"acknowledged": 0, "remaining": 0,
                    "reason": "no readable queue to acknowledge"}

        pending = [r for r in payload.get("new", []) if isinstance(r, dict)] \
            if isinstance(payload.get("new"), list) else []
        if keys is None:
            kept = []
        else:
            wanted = set(keys)
            kept = [r for r in pending if role_key(r) not in wanted]

        payload["new"] = kept
        payload["new_count"] = len(kept)
        # RECOMPUTED, not cleared. Acking one role out of five hundred must not switch
        # the overflow warning off while the overflow is still true.
        payload["pending_overflow"] = len(kept) > PENDING_WARN_AT
        payload["acknowledged_at"] = datetime.now(timezone.utc).isoformat(
            timespec="seconds")
        write_queue_payload(repo_root, payload)
    return {"acknowledged": len(pending) - len(kept), "remaining": len(kept)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--all", action="store_true", dest="all_rows",
                    help="return every pending role (the daily table), ignoring --top")
    ap.add_argument("--ack", action="append", metavar="KEY", default=[],
                    help="acknowledge one rendered role by its ack_keys value; "
                         "repeatable. Run AFTER the roles have been rendered.")
    ap.add_argument("--ack-all", action="store_true",
                    help="acknowledge the entire pending log. Only safe when the whole "
                         "log was rendered -- prefer --ack with explicit keys.")
    args = ap.parse_args()
    root = Path(args.repo_root)
    if args.ack or args.ack_all:
        result = acknowledge(root, None if args.ack_all else args.ack)
    else:
        result = read_queue(root, args.top, all_rows=args.all_rows)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
