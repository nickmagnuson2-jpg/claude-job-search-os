"""A failed copy of ~/.claude into the backup tree must not end as a complete backup.

The script ignored the exit status of every mirror copy and still printed "Done" at exit 0.
git, gh, rsync and cp are stubs placed first in PATH, HOME and the work tree are temp
directories, so nothing here can reach a real repository, remote or ~/.claude.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "backup-data.sh"

# Logs its arguments. The first $FAIL_TIMES calls whose arguments contain $FAIL_ON exit $FAIL_CODE.
STUB = """#!/bin/bash
name="$(basename "$0")"
echo "$name $*" >> "$STUB_LOG"
if [ "$name" = "${FAIL_CMD:-}" ] && [[ "$*" == *"$FAIL_ON"* ]]; then
  n=$(grep -c "^$name .*$FAIL_ON" "$STUB_LOG")
  [ "$n" -le "$FAIL_TIMES" ] && exit "$FAIL_CODE"
fi
[[ "$*" == *"remote get-url"* ]] && echo stub
exit 0
"""


@pytest.fixture
def world(tmp_path):
    work, home, stubs = tmp_path / "repo", tmp_path / "home", tmp_path / "stubs"
    (work / "tools").mkdir(parents=True)
    shutil.copy(SCRIPT, work / "tools" / "backup-data.sh")
    (work / "tools" / ".private-backup.conf").write_text(
        f'PRIVATE_GIT_DIR="{tmp_path / "overlay.git"}"\nPRIVATE_REPO_URL="stub"\n', encoding="utf-8")
    stubs.mkdir()
    for name in ("git", "gh", "rsync", "cp"):
        (stubs / name).write_text(STUB, encoding="utf-8")
        (stubs / name).chmod(0o755)
    claude = home / ".claude"
    # The script derives this folder name from its own path.
    own = claude / "projects" / str(work).replace("/", "-") / "memory"
    for d in (own, claude / "hooks", claude / "skills",
              claude / "projects" / "peer-a" / "memory", claude / "projects" / "peer-b" / "memory"):
        d.mkdir(parents=True)
        (d / "f.md").write_text("x", encoding="utf-8")
    (claude / "settings.json").write_text("{}", encoding="utf-8")
    return tmp_path


def _run(world, **env):
    log = world / "calls.log"
    r = subprocess.run(
        ["bash", str(world / "repo" / "tools" / "backup-data.sh")],
        capture_output=True, text=True, cwd=str(world),
        env={"PATH": f"{world / 'stubs'}:/usr/bin:/bin", "HOME": str(world / "home"),
             "SEALED_HOME": str(world / "no-sealed"), "STUB_LOG": str(log),
             "TMPDIR": str(world), **env})
    return r, log.read_text(encoding="utf-8").splitlines()


def _pushed(calls):
    return any(re.match(r"git .* push origin master$", c) for c in calls)


# Every copy the script makes, by a part of its source path.
COPIES = {
    "own_memory": ("rsync", "-repo/memory/ "),
    "hooks": ("rsync", ".claude/hooks/ "),
    "skills": ("rsync", ".claude/skills/ "),
    "settings": ("cp", ".claude/settings.json "),
    "peer_memory": ("rsync", "projects/peer-a/memory/ "),
}


@pytest.mark.parametrize("code", ["1", "11", "23"])
@pytest.mark.parametrize("which", COPIES)
def test_failed_copy_ends_nonzero_after_the_rest_is_pushed(world, which, code):
    cmd, source = COPIES[which]
    r, calls = _run(world, FAIL_CMD=cmd, FAIL_ON=source, FAIL_TIMES="9", FAIL_CODE=code)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "Done." not in r.stdout
    assert source.strip().rstrip("/") in r.stderr, "the failed source is named"
    assert "1 copy(ies)" in r.stderr.splitlines()[-1] and "INCOMPLETE" in r.stderr.splitlines()[-1]
    # The other copies and the user's own data do not depend on this one: still backed up.
    for other_cmd, other in COPIES.values():
        assert any(c.startswith(other_cmd + " ") and other in c for c in calls), other
    assert _pushed(calls)


def test_every_failed_copy_is_counted(world):
    r, calls = _run(world, FAIL_CMD="rsync", FAIL_ON="", FAIL_TIMES="99", FAIL_CODE="23")
    assert r.returncode != 0
    assert "5 copy(ies)" in r.stderr.splitlines()[-1], r.stderr
    assert _pushed(calls)


# macOS rsync exits 23 both for a file it may not read and for one deleted during the copy,
# so the second try is what tells them apart: the deleted file is no longer listed.
@pytest.mark.parametrize("code", ["23", "24"])
def test_a_copy_that_succeeds_on_the_second_try_is_a_complete_backup(world, code):
    r, calls = _run(world, FAIL_CMD="rsync", FAIL_ON=".claude/skills/ ", FAIL_TIMES="1",
                    FAIL_CODE=code)
    assert r.returncode == 0, r.stderr
    assert "Done." in r.stdout


def test_files_vanishing_on_both_tries_are_a_warning(world):
    """rsync 24: every file that still exists was copied, so nothing is missing."""
    r, calls = _run(world, FAIL_CMD="rsync", FAIL_ON=".claude/skills/ ", FAIL_TIMES="9",
                    FAIL_CODE="24")
    assert r.returncode == 0, r.stderr
    assert "Done." in r.stdout
    assert "WARNING" in r.stderr and ".claude/skills" in r.stderr


def test_a_mirror_folder_that_cannot_be_made_is_a_failed_copy(world):
    mirror = world / "repo" / "memory" / "global-claude-mirror"
    mirror.mkdir(parents=True)
    (mirror / "hooks").write_text("a file where the folder belongs", encoding="utf-8")
    r, calls = _run(world)
    assert r.returncode != 0
    assert "Done." not in r.stdout
    assert ".claude/hooks" in r.stderr.splitlines()[-2]
    assert _pushed(calls)


def test_an_unreadable_peer_memory_is_not_taken_for_an_empty_one(world):
    if os.geteuid() == 0:
        pytest.skip("root can read a mode-000 directory")
    shut = world / "home" / ".claude" / "projects" / "peer-a" / "memory"
    shut.chmod(0)
    try:
        r, calls = _run(world, FAIL_CMD="rsync", FAIL_ON="peer-a", FAIL_TIMES="9", FAIL_CODE="23")
    finally:
        shut.chmod(0o755)
    assert r.returncode != 0
    assert "peer-a" in r.stderr
    assert _pushed(calls)


def test_all_copies_good_prints_done(world):
    r, calls = _run(world)
    assert r.returncode == 0, r.stderr
    assert "Done." in r.stdout
    assert _pushed(calls)
