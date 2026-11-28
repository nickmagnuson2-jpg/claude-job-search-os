#!/usr/bin/env python3
"""The design checklist every swarm build must meet, and its shadow-row writer.

ONE DEFINITION. The 13 items live here and nowhere else; launch_swarm.brief_check and
land_branch read them from this module (Nick's ruling on the checklist shape,
data/workstreams/orchestration.md, 2026-11-28).

SHADOW ROWS. `record` is the only writer of a run's shadow-rows.jsonl: one validated row per
refusal, rework round, review finding at P0/P1, or fix after landing, tagged with the item
1-13 that would have caught it earlier, or `none`. The close-out `evaluate` reads these rows,
so a malformed row is refused rather than counted.

    PYTHONIOENCODING=utf-8 python3 tools/design_checklist.py record \\
        --file output/<run>/shadow-rows.jsonl --kind refusal --section S2 --item 7 \\
        --source tools/land_branch.py:412 --what "land_branch refused: no mutation record"

Exit 0 written; exit 2 refused (JSON names the field); nothing is written on a refusal.

The source check is SHAPE ONLY: a git sha (7-40 hex), `ledger:<n>[.F<k>]`, a URL, or a
repo-relative path with an extension (optional `:line`). It does not resolve the reference,
because rows cite paths in other worktrees and ledger ids in the main checkout. What it
refuses is a row with no reference at all, which is the row the close-out cannot check.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402


@dataclass(frozen=True)
class Item:
    n: int
    key: str
    text: str
    checked_at: tuple  # "launch" (brief_check reads a field) and/or "landing" (land_branch)


ITEMS = (
    Item(1, "measure_first", "a Baseline command, its value and the date it ran, before any build", ("launch",)),
    Item(2, "source_fault", "a workaround names the source fix filed in the same report", ("launch",)),
    Item(3, "one_definition", "a rule or domain constant has one definition, guarded by a single-source test", ("landing",)),
    Item(4, "script_writer", "state the section writes goes through a named script writer", ("launch",)),
    Item(5, "no_hand_writes", "the writer is the only writer: a guard or test names it", ("landing",)),
    Item(6, "wired_reader", "every output has a reader that references it, and when Nick last ran it", ("landing",)),
    Item(7, "proven_by_breaking", "a mutation record for the branch tree with 0 unexplained survivors", ("landing",)),
    Item(8, "numbers_have_sources", "every number names its command and denominator", ("launch",)),
    Item(9, "audience", "the output's audience: product, factory or owner-only", ("launch",)),
    Item(10, "shared_file_ownership", "which copy of a shared ledger or file the section writes", ("launch",)),
    Item(11, "review_bar", "every review states its bar: threat model, what counts, when it stops", ("launch",)),
    Item(12, "clean_base", "the branch is cut from main, not from an unlanded branch", ("launch",)),
    Item(13, "provider_fallback", "what the section does when a review provider runs out", ("launch",)),
)
BY_N = {i.n: i for i in ITEMS}

KINDS = ("refusal", "rework", "finding", "post_land_fix")
SEVERITIES = ("P0", "P1")
SECTION_RE = re.compile(r"^(?:[SL]\d+[a-z]?|org)$")
SOURCE_RES = (
    re.compile(r"^[0-9a-f]{7,40}$"),
    re.compile(r"^ledger:\d+(?:\.F\d+)?$"),
    re.compile(r"^https?://\S+$"),
    re.compile(r"^[\w.~-]+(?:/[\w.@~-]+)*\.\w+(?::\d+(?:-\d+)?)?$"),
)


class RowError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _source_ok(src: str) -> bool:
    return any(rx.match(src) for rx in SOURCE_RES)


def validate_row(*, kind, section, item, source, what, severity) -> dict:
    """The row as it will be written, or RowError naming the first bad field."""
    if kind not in KINDS:
        raise RowError("kind", f"kind {kind!r} is not one of {', '.join(KINDS)}")
    if not section or not SECTION_RE.match(section):
        raise RowError("section", f"section {section!r} is not S<n>, L<n> or org")
    if item == "none":
        item_v = "none"
    elif item is not None and re.fullmatch(r"\d{1,2}", item) and int(item) in BY_N:
        item_v = int(item)
    else:
        raise RowError("item", f"item {item!r} is not 1-13 or none")
    src = (source or "").strip()
    if not src or not _source_ok(src):
        raise RowError("source", f"source {source!r} is not a reference (sha, ledger:<n>, URL, "
                                 f"or repo path with an extension and optional :line)")
    if not what or not what.strip() or "\n" in what:
        raise RowError("what", "what must be one non-empty line")
    if kind == "finding":
        if severity not in SEVERITIES:
            raise RowError("severity", f"a finding row needs --severity P0 or P1, got {severity!r}")
    elif severity is not None:
        raise RowError("severity", "--severity is only for kind finding")
    row = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "kind": kind,
           "section": section, "item": item_v, "source": src, "what": what.strip()}
    if severity:
        row["severity"] = severity
    return row


def _check_file(path: Path) -> None:
    if path.suffix != ".jsonl":
        raise RowError("file", f"{path} is not a .jsonl file")
    if path.exists():
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                json.loads(line)
            except json.JSONDecodeError:
                raise RowError("file", f"{path}:{n} is not JSON; fix the file before appending")


def record(path: Path, row: dict) -> None:
    with inbox_lock.file_lock(path):
        _check_file(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())


def _refuse(e: RowError) -> int:
    print(json.dumps({"status": "refused", "field": e.field, "message": str(e)}))
    return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="append one validated shadow row")
    r.add_argument("--file", required=True)
    r.add_argument("--kind", required=True)
    r.add_argument("--section", required=True)
    r.add_argument("--item", required=True)
    r.add_argument("--source")
    r.add_argument("--what", required=True)
    r.add_argument("--severity")
    sub.add_parser("items", help="print the 13 items as JSON")
    a = ap.parse_args(argv)

    if a.cmd == "items":
        print(json.dumps([i.__dict__ for i in ITEMS], indent=2))
        return 0
    path = Path(a.file)
    try:
        if path.suffix != ".jsonl":
            raise RowError("file", f"{path} is not a .jsonl file")
        row = validate_row(kind=a.kind, section=a.section, item=a.item, source=a.source,
                           what=a.what, severity=a.severity)
        record(path, row)
    except RowError as e:
        return _refuse(e)
    print(json.dumps({"status": "ok", "file": str(path), "row": row}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
