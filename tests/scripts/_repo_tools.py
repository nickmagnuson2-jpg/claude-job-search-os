"""The tools/*.py files a test scan should see: the repo's own, not the owner's private ones.

A test that globs tools/ on disk also sees files .gitignore keeps out of the public repo
(private local tools in the main checkout). Their content is not this repo's code, so a scan
of them fails in a main-checkout run and passes in a clean worktree: on 2026-12-02 two
suites failed this way (test_every_tool_imports_as_part_of_the_tools_package on a private
pitch generator, test_detector_finds_todays_known_sites on a private granola tool).

This lists what git lists: tracked files plus untracked files that are not ignored, so a
tool a session has written but not yet added is still scanned. A git failure raises rather
than falling back to the disk glob, because the fallback is the defect.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def repo_tool_files(root: Path, recursive: bool = False) -> list[Path]:
    """Sorted paths of root/tools/*.py (or every .py under tools/ when recursive) that are
    tracked or untracked-but-not-ignored. Files git lists but the disk no longer has are
    dropped."""
    # GIT_* stripped (Fable 2334.F2): an exported GIT_DIR or GIT_WORK_TREE (a hook, the
    # overlay backup) overrides -C and would list another repository's files.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
         "--exclude-standard", "--", "tools/"],
        capture_output=True, text=True, check=True, timeout=60, env=env,
    )
    out = set()
    for rel in r.stdout.split("\0"):
        parts = rel.split("/")
        if not rel.endswith(".py") or parts[0] != "tools":
            continue
        if not recursive and len(parts) != 2:
            continue
        p = root / rel
        if p.is_file():
            out.add(p)
    return sorted(out)
