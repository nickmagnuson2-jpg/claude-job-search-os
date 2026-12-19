"""outreach_read.py - the one reader for data/outreach-log.md table rows."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_vocab  # noqa: E402

COLUMNS = ("date", "skill", "channel", "recipient", "company", "subject", "status")


class LogError(Exception):
    """Unreadable or structurally malformed log (outreach_status exit 1)."""


def check_structure(text: str, allow_empty: bool = False) -> None:
    """Raise LogError when the log's table is malformed: a row whose width is not 7 or 8
    cells or differs from the header's, a bad Artifact cell, or (unless allow_empty) no data
    rows at all. It reads no row for use; the rows come from parse_rows (and, for a send, from
    outreach_sends.sends). A half-done migration fails loudly instead of reading as a mix."""
    width, rows = None, 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.split("|")]
        # ['', 7 or 8 cells, ''] == 9 or 10 parts. The eighth cell is Artifact (2026-10-26).
        if len(cells) not in (9, 10):
            raise LogError(f"malformed table row at line {lineno}: {len(cells) - 2} columns, expected 7 or 8")
        if width is None:
            width = len(cells)
        elif len(cells) != width:
            raise LogError(f"malformed table row at line {lineno}: {len(cells) - 2} columns, "
                           f"the header has {width - 2}")
        values = cells[1:-1]
        # The header cell reads `Artifact` and the separator `---`: neither is a token.
        if values[0].lower() == "date" or set("".join(values)) <= set("- "):
            continue
        problem = artifact_vocab.check_cell(values[7] if len(values) == 8 else "")
        if problem:
            raise LogError(f"bad Artifact cell at line {lineno}: {problem}")
        rows += 1
    if not rows and not allow_empty:   # only the appender starts from a header-only log
        raise LogError("no data rows found in log")


def parse_rows(content: str) -> list[dict]:
    """Every outreach-log row as a record, in file order.

    Columns: Date | Skill | Channel | Recipient | Company | Subject | Status.
    A row needs all seven cells. The header row, and a separator row (first cell
    only '-', ':' and spaces), are skipped. A row also carries `_line` (its 1-based line in
    the file) and `artifact` (the eighth cell, "" when the log has none).
    """
    rows = []
    for lineno, line in enumerate(content.splitlines(), start=1):
        if not line.startswith("|"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 7 or cols[0] == "Date" or set(cols[0]) <= set("-: "):
            continue
        rows.append({**dict(zip(COLUMNS, cols[:7])),
                     "artifact": cols[7] if len(cols) > 7 else "", "_line": lineno})
    return rows
