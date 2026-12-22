"""tests: every tools/ file that tools/backup-data.sh force-stages is also gitignored.

backup-data.sh force-adds private files (STAGE_PATHS) into the private backup repo. A file it
names under tools/ is private, so .gitignore must hide it from the public repo. The two lists are
kept by hand; this test fails when they drift. One row per case."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "backup-data.sh"
ENTRY_RE = re.compile(r'^\s*"\$WORK_TREE/(tools/[^"/]+)"\s*$')
PRIVATE_TOOLS = ("tools/private_gen_a.py", "tools/private_gen_b.py")


def stage_tool_files(text: str) -> list:
    """The tools/ file entries (not directories) of the STAGE_PATHS array in `text`."""
    m = re.search(r"^STAGE_PATHS=\($(.*?)^\)$", text, re.M | re.S)
    assert m, "no STAGE_PATHS=( ... ) block"
    return [e.group(1) for e in map(ENTRY_RE.match, m.group(1).splitlines()) if e]


def not_ignored(paths: list, repo: Path = ROOT) -> list:
    """The paths that the repo's ignore rules do not hide (git check-ignore --no-index)."""
    out = []
    for p in paths:
        r = subprocess.run(["git", "-C", str(repo), "check-ignore", "--no-index", "-q", "--", p])
        if r.returncode != 0:
            out.append(p)
    return out


def test_every_staged_private_tool_is_gitignored():
    assert not_ignored(stage_tool_files(SCRIPT.read_text())) == []


@pytest.mark.parametrize("path", PRIVATE_TOOLS)
def test_the_private_tool_scripts_are_staged_and_ignored(path):
    assert path in stage_tool_files(SCRIPT.read_text())
    assert not_ignored([path]) == []


def test_the_check_sees_an_uncovered_entry():
    text = 'STAGE_PATHS=(\n  "$WORK_TREE/tools/not_in_gitignore_x.py"\n  "$WORK_TREE/data/"\n)\n'
    files = stage_tool_files(text)
    assert files == ["tools/not_in_gitignore_x.py"]
    assert not_ignored(files) == files
