"""_repo_tools.repo_tool_files: test scans see the repo's tools, never gitignored private ones
(2026-12-02: two suites failed in main-checkout runs on gitignored tools/*.py)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from _repo_tools import repo_tool_files


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def make_repo(root: Path) -> Path:
    """tools/ holding: a tracked tool, a gitignored tool, an untracked-not-ignored tool,
    a tracked nested tool, a tracked non-.py file, and a tracked tool deleted from disk."""
    (root / "tools" / "sub").mkdir(parents=True)
    files = {
        "tools/tracked.py": "x = 1\n",
        "tools/private.py": "x = 2\n",
        "tools/new_one.py": "x = 3\n",
        "tools/sub/nested.py": "x = 4\n",
        "tools/notes.md": "n\n",
        "tools/gone.py": "x = 5\n",
        "toolsx/decoy.py": "x = 6\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    (root / ".gitignore").write_text("/tools/private.py\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", ".gitignore", "tools/tracked.py", "tools/sub/nested.py",
         "tools/notes.md", "tools/gone.py", "toolsx/decoy.py")
    (root / "tools" / "gone.py").unlink()
    return root


def _names(paths, root):
    return [p.relative_to(root).as_posix() for p in paths]


def test_flat_lists_tracked_and_new_but_not_ignored(tmp_path):
    root = make_repo(tmp_path)
    assert _names(repo_tool_files(root), root) == ["tools/new_one.py", "tools/tracked.py"]


def test_recursive_adds_nested(tmp_path):
    root = make_repo(tmp_path)
    assert _names(repo_tool_files(root, recursive=True), root) == [
        "tools/new_one.py", "tools/sub/nested.py", "tools/tracked.py"]


def test_paths_are_absolute_under_root(tmp_path):
    root = make_repo(tmp_path)
    assert all(p.is_absolute() and p.is_file() for p in repo_tool_files(root))


def test_not_a_repo_raises_instead_of_globbing(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "a.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(subprocess.CalledProcessError):
        repo_tool_files(tmp_path)


def test_real_repo_excludes_every_ignored_tool():
    """Real data: whatever gitignored tools/*.py this checkout holds (none in a clean
    worktree, three in the owner's main checkout on 2026-12-02) are not listed."""
    root = Path(__file__).resolve().parents[2]
    ignored = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--others", "--ignored", "--exclude-standard",
         "--", "tools/"], capture_output=True, text=True, check=True).stdout.split()
    listed = set(_names(repo_tool_files(root, recursive=True), root))
    assert listed and not (listed & {p for p in ignored if p.endswith(".py")})
