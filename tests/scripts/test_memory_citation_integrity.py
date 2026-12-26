"""Guard: no skill or CLAUDE.md cites a memory file that resolves nowhere.

fable-audit 2026-07-07 #1 — six skill citations pointed at memory files that had
been archived and deleted, creating recall dead-ends (and ghost-fact risk). Every
memory citation on the public surface must resolve as a live memory file OR appear
in an archive rollup.

Reads the MAIN checkout's memory folder, also in a linked worktree: a worktree's own folder
is empty or nearly so. Skips where that folder holds no .md file (e.g. public CI), since the
memory dir is personal.
"""
import importlib.util
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
from hook_runtime import claude_project_dir  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

MEM = claude_project_dir(main_checkout(REPO)) / "memory"

# Code names written like a memory file.
NOT_MEMORY = {"project_root"}

# Only match citation-shaped references: [[slug]], `slug`, or `memory/slug.md`.
# This avoids false positives on code identifiers like user_id / project_root.
_SLUG = r"(?:feedback|reference|project|user)_[a-z0-9_]+"
CITATION = re.compile(
    r"\[\[(" + _SLUG + r")\]\]"                       # [[slug]]
    r"|`(?:memory/)?(" + _SLUG + r")(?:\.md)?`"       # `slug` or `memory/slug.md`
)


def _iter_citations(text):
    for m in CITATION.finditer(text):
        slug = m.group(1) or m.group(2)
        if slug not in NOT_MEMORY:
            yield slug


@pytest.mark.skipif(not any(MEM.glob("*.md")),
                    reason="memory sidecar not present or empty (public CI env)")
def test_no_dead_memory_citations_on_public_surface():
    archives = [p.read_text(encoding="utf-8", errors="ignore") for p in MEM.glob("archive-*.md")]

    def resolves(slug):
        if (MEM / f"{slug}.md").exists():
            return True
        return any(slug in a for a in archives)

    surface = list((REPO / ".claude" / "skills").glob("*/SKILL.md")) + [REPO / "CLAUDE.md"]
    dead = []
    for f in surface:
        text = f.read_text(encoding="utf-8", errors="ignore")
        for slug in sorted(set(_iter_citations(text))):
            if not resolves(slug):
                dead.append(f"{f.relative_to(REPO)} -> {slug}")

    assert not dead, "Memory citations resolving nowhere (file or archive):\n" + "\n".join(dead)


def test_a_code_name_is_not_a_citation():
    text = "`project_root` and `project_example` and [[feedback_example]]"
    assert list(_iter_citations(text)) == ["project_example", "feedback_example"]


@pytest.mark.parametrize("files, skipped", [
    (None, True),                       # no folder
    ([], True),                         # an empty folder
    (["notes.txt"], True),              # a folder with no memory file
    (["feedback_x.md"], False),         # a real memory folder
])
def test_the_citation_check_is_skipped_without_memory_files(tmp_path, monkeypatch, files, skipped):
    if files is not None:
        _memory_folder(tmp_path, main_checkout(REPO), files)
    assert _is_skipped(tmp_path, monkeypatch) is skipped


def test_a_worktrees_own_memory_folder_is_not_read(tmp_path, monkeypatch):
    if main_checkout(REPO) == REPO:
        pytest.skip("not a linked worktree")
    _memory_folder(tmp_path, REPO, ["MEMORY.md"])
    assert _is_skipped(tmp_path, monkeypatch) is True


def _memory_folder(config, checkout, files):
    mem = claude_project_dir(checkout, config) / "memory"
    mem.mkdir(parents=True)
    for name in files:
        (mem / name).write_text("x", encoding="utf-8")


def _is_skipped(config, monkeypatch):
    """What the real skip mark says when this file is loaded under another config folder."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    spec = importlib.util.spec_from_file_location("citation_module_under_test", __file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mark, = module.test_no_dead_memory_citations_on_public_surface.pytestmark
    return bool(mark.args[0])
