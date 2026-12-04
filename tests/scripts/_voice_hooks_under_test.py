"""The voice hooks an in-process test judges: the repo's tools/, or staged candidates.

A guard change is staged outside tools/ until its owner installs it (brief rule 5). With
STAGED_HOOKS_DIR set, tools/ is copied once per run into a temp tree (tracked files only,
tools/new_guard.copy_tracked_tools), the staged check_*.py and mannered-phrases.txt replace
their copies there, and that tree goes first on sys.path, so a hook's by-name imports of its
siblings resolve to the staged set. The repo's tools/ is never written. Not a test module
(no test_ prefix), so pytest does not collect it.
"""
import atexit
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_TOOLS = Path(__file__).resolve().parents[2] / "tools"
_TREE = None


def tools_dir() -> Path:
    global _TREE
    staged = os.environ.get("STAGED_HOOKS_DIR")
    if not staged:
        return REPO_TOOLS
    if _TREE is None:
        root = Path(tempfile.mkdtemp(prefix="staged-voice-hooks-"))
        atexit.register(shutil.rmtree, root, ignore_errors=True)
        tree = root / "tools"
        spec = importlib.util.spec_from_file_location("new_guard_copy", REPO_TOOLS / "new_guard.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.copy_tracked_tools(REPO_TOOLS, tree)
        for pattern in ("check_*.py", "mannered-phrases.txt"):
            for candidate in Path(staged).glob(pattern):
                shutil.copyfile(candidate, tree / candidate.name)
        sys.path.insert(0, str(tree))
        _TREE = tree
    return _TREE


def load(name: str, alias: "str | None" = None):
    """Import tools/<name>.py (or its staged copy) as a fresh module named alias."""
    spec = importlib.util.spec_from_file_location(alias or name, tools_dir() / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
