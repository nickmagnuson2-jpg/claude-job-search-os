"""Every tool that a table row of docs/tools-reference.md or docs/hooks.md describes exists.

test_tools_documented.py checks the other direction (each tool has a row). Six rows described
tools that were deleted or never committed, so a session looked for a tool that is not there.
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROW_RE = re.compile(r"^\|\s*`([\w-]+\.py)`\s*\|(.*)$", re.M)


def rows_without_a_tool(docs_text: str, exists) -> list[str]:
    """A row that begins with "retired" may stay: it says where the tool went."""
    return [name for name, rest in ROW_RE.findall(docs_text)
            if not exists(name) and not rest.lstrip(" *").startswith("retired")]


@pytest.mark.parametrize("row,expected", [
    ("| `gone.py` | does x |", ["gone.py"]),
    ("| `gone.py` | does x and replaces a retired tool |", ["gone.py"]),
    ("| `gone.py` | **retired 2026-01-01, in git at abc** was x |", []),
    ("| `gone.py` | retired 2026-01-01 |", []),
    ("| `here.py` | does x |", []),
    ("text on `gone.py` outside a table", []),
])
def test_a_row_for_a_tool_that_does_not_exist(row, expected):
    assert rows_without_a_tool(f"| Tool | What |\n{row}\n", {"here.py"}.__contains__) == expected


def test_live_every_row_names_a_tool_that_exists():
    text = "\n".join((REPO / d).read_text(encoding="utf-8")
                     for d in ("docs/tools-reference.md", "docs/hooks.md"))
    assert len(ROW_RE.findall(text)) > 100, "the table rows were not found; the pattern is broken"
    assert rows_without_a_tool(text, lambda n: (REPO / "tools" / n).is_file()) == []
