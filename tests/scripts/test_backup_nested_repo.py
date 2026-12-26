"""The backup refuses a nested git repo and stops discarding git's staging error.

2026-12-20 (swarm 122026 S3): a nested repo under output/ made `git add --force output/`
fail, and the staging loop threw git's message away (`2>/dev/null`) and still printed
"Done". Nothing under output/ reached the private backup from 2026-12-09 to 2026-12-20.

These tests run the real script against a throwaway work tree, overlay git dir and bare
remote. HOME is an empty directory and SEALED_HOME points at an empty temp directory,
so neither ~/.claude nor the sealed sibling is ever read.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "backup-data.sh"


def _git(git_dir, *args):
    r = subprocess.run(["git", f"--git-dir={git_dir}", *args],
                       capture_output=True, text=True)
    return r.stdout.splitlines()


@pytest.fixture
def world(tmp_path):
    """A work tree named `repo` holding every STAGE_PATHS entry, its overlay git dir, a bare remote."""
    work, overlay, remote = tmp_path / "repo", tmp_path / "overlay.git", tmp_path / "remote.git"
    (work / "tools").mkdir(parents=True)
    block = SCRIPT.read_text(encoding="utf-8").split("STAGE_PATHS=(", 1)[1].split("\n)", 1)[0]
    for rel in re.findall(r'"\$WORK_TREE/([^"]+)"', block):
        target = work / rel
        if rel.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
            (target / ".keep").write_text("", encoding="utf-8")
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x\n", encoding="utf-8")
    (work / "output" / "dossier.md").write_text("dossier\n", encoding="utf-8")
    shutil.copy(SCRIPT, work / "tools" / "backup-data.sh")
    (work / "tools" / ".private-backup.conf").write_text(
        f'PRIVATE_GIT_DIR="{overlay}"\nPRIVATE_REPO_URL="https://example.invalid/{tmp_path.name}/remote"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(overlay)], check=True)
    _git(overlay, "remote", "add", "origin", str(remote))
    _git(overlay, "config", "user.email", "t@example.invalid")
    _git(overlay, "config", "user.name", "Test")
    return work, overlay, remote, tmp_path


def _backup(world, *args, env=None):
    work, _, _, tmp = world
    home = tmp / "home"          # an empty HOME: no ~/.claude to mirror
    home.mkdir(exist_ok=True)
    sealed = tmp / "no-sealed"   # an empty sealed home: the real sibling is never read
    sealed.mkdir(exist_ok=True)
    return subprocess.run(
        ["bash", str(work / "tools" / "backup-data.sh"), *args], capture_output=True, text=True,
        cwd=str(tmp),
        env={**os.environ, "HOME": str(home), "SEALED_HOME": str(sealed), **(env or {})})


def _commits(git_dir):
    return _git(git_dir, "rev-list", "--all")


def _nest_dir(work, rel):
    """A real nested repo: `git init` makes a .git directory."""
    d = work / rel
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    (d / "inner.txt").write_text("inner\n", encoding="utf-8")
    return d


def _nest_file(work, rel):
    """A worktree-style checkout: `.git` is a FILE pointing at a git dir elsewhere."""
    d = work / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / ".git").write_text("gitdir: /nowhere/worktrees/x\n", encoding="utf-8")
    return d


# One row per spelling of "a nested repo below a staged path".
NESTED = [
    ("dir_under_output", _nest_dir, "output/swarm-x/s1-scratch/repo"),
    ("dir_direct_child", _nest_dir, "output/repo"),
    ("file_under_output", _nest_file, "output/wt"),
    ("dir_under_data", _nest_dir, "data/sub/repo"),
    ("dir_under_memory", _nest_dir, "memory/global-claude-mirror/skills/x"),
    ("dir_name_with_space", _nest_dir, "output/a b/repo"),
]


@pytest.mark.parametrize("name,make,rel", NESTED, ids=[n[0] for n in NESTED])
def test_nested_repo_refuses_before_commit(world, name, make, rel):
    work, overlay, remote, _ = world
    make(work, rel)
    r = _backup(world)
    assert r.returncode != 0, r.stdout + r.stderr
    assert f"NESTED GIT REPO: {rel}\n" in r.stderr, r.stderr
    assert _commits(overlay) == [], "nothing may be committed"
    assert _commits(remote) == [], "nothing may be pushed"
    assert "Done." not in r.stdout


def test_every_nested_repo_is_named(world):
    work, overlay, _, _ = world
    _nest_dir(work, "output/one/repo")
    _nest_file(work, "data/two")
    r = _backup(world)
    assert r.returncode != 0
    assert "NESTED GIT REPO: output/one/repo\n" in r.stderr, r.stderr
    assert "NESTED GIT REPO: data/two\n" in r.stderr, r.stderr
    assert _commits(overlay) == []


def test_refused_path_exits_nonzero_with_gits_message(world):
    """A staging error other than 'matches no file' fails the run and shows git's message."""
    work, overlay, remote, _ = world
    if os.geteuid() == 0:
        pytest.skip("root can read a mode-000 file")
    bad = work / "output" / "locked.md"
    bad.write_text("secret\n", encoding="utf-8")
    bad.chmod(0)
    try:
        r = _backup(world)
    finally:
        bad.chmod(0o644)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "locked.md" in r.stderr, "git's own message must reach stderr: " + r.stderr
    assert _commits(overlay) == [], "nothing may be committed"
    assert _commits(remote) == [], "nothing may be pushed"
    assert "Done." not in r.stdout


# One row per locale git may answer in: the missing-path verdict must not depend on the
# language of git's message (Grok r1 F2: git here prints German, French, Spanish).
LOCALES = [None, "de_DE.UTF-8", "fr_FR.UTF-8", "es_ES.UTF-8"]


@pytest.mark.parametrize("locale", LOCALES, ids=["default", "de", "fr", "es"])
def test_missing_optional_path_is_named_and_run_goes_on(world, locale):
    """The 2026-10-13 contract: a path that matches no file is named and the rest go in."""
    work, overlay, remote, _ = world
    gone = work / "framework" / "voice-reference.md"
    gone.unlink()
    env = {"LC_ALL": locale, "LANG": locale, "LANGUAGE": ""} if locale else None
    r = _backup(world, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert str(gone) in r.stderr
    assert len(_commits(remote)) == 1
    files = _git(overlay, "ls-tree", "-r", "--name-only", "HEAD")
    assert "output/dossier.md" in files


def test_clean_tree_commits_and_pushes(world):
    work, overlay, remote, _ = world
    r = _backup(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Done." in r.stdout
    assert len(_commits(remote)) == 1
    files = _git(overlay, "ls-tree", "-r", "--name-only", "HEAD")
    assert "output/dossier.md" in files
    assert not [f for f in files if f.endswith("/.git") or "/.git/" in f]


def test_check_nested_names_repos_and_writes_nothing(world):
    work, overlay, _, _ = world
    _nest_dir(work, "output/x/repo")
    r = _backup(world, "--check-nested")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "NESTED GIT REPO: output/x/repo\n" in r.stderr
    assert _commits(overlay) == []
    assert _git(overlay, "ls-files") == [], "check-only must not stage anything"


def test_check_nested_clean_exits_zero_and_needs_no_config(world):
    work, overlay, _, _ = world
    (work / "tools" / ".private-backup.conf").unlink()
    r = _backup(world, "--check-nested")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 nested" in r.stdout
    assert _git(overlay, "ls-files") == []


def test_unknown_flag_refused(world):
    r = _backup(world, "--chek-nested")
    assert r.returncode == 2, r.stdout + r.stderr


def test_no_discarded_staging_error_in_script():
    """The Baseline grep of the brief: the staging add must not discard git's stderr."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'add --force "$path" 2>/dev/null' not in text


# The mirrors copy a .git-less tree: a skill installed as a git clone under ~/.claude
# must not turn into a nested repo inside the backup (2026-12-20 real-tree scan found
# exactly that: memory/global-claude-mirror/skills/<clone>).
def _home_with_cloned_skill(world, stale_mirror_git=False):
    work, _, _, tmp = world
    skill = tmp / "home" / ".claude" / "skills" / "cloned"
    skill.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(skill)], check=True)
    (skill / "SKILL.md").write_text("skill\n", encoding="utf-8")
    hook = tmp / "home" / ".claude" / "hooks" / "cloned-hook"
    hook.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(hook)], check=True)
    (hook / "h.js").write_text("hook\n", encoding="utf-8")
    peer = tmp / "home" / ".claude" / "projects" / "peer" / "memory"
    peer.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(peer)], check=True)
    (peer / "rule.md").write_text("rule\n", encoding="utf-8")
    if stale_mirror_git:
        stale = work / "memory" / "global-claude-mirror" / "skills" / "cloned"
        stale.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(stale)], check=True)


@pytest.mark.parametrize("stale", [False, True], ids=["fresh_mirror", "stale_git_in_mirror"])
def test_mirrors_drop_git_and_keep_files(world, stale):
    work, overlay, remote, _ = world
    _home_with_cloned_skill(world, stale_mirror_git=stale)
    r = _backup(world)
    assert r.returncode == 0, r.stdout + r.stderr
    files = _git(overlay, "ls-tree", "-r", "--name-only", "HEAD")
    assert "memory/global-claude-mirror/skills/cloned/SKILL.md" in files
    assert "memory/global-claude-mirror/hooks/cloned-hook/h.js" in files
    assert "memory/global-claude-mirror/projects/peer/memory/rule.md" in files
    assert not (work / "memory" / "global-claude-mirror" / "skills" / "cloned" / ".git").exists()
    assert not [f for f in files if f.endswith("/.git") or "/.git/" in f]


def test_unreadable_directory_fails_the_scan(world):
    """A directory find cannot read could hide a nested repo: the scan fails, nothing commits."""
    work, overlay, remote, _ = world
    if os.geteuid() == 0:
        pytest.skip("root can read a mode-000 directory")
    shut = work / "output" / "shut"
    shut.mkdir()
    shut.chmod(0)
    try:
        r = _backup(world, "--check-nested")
        full = _backup(world)
    finally:
        shut.chmod(0o755)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "could not scan every directory below" in r.stderr
    assert full.returncode != 0
    assert "could not scan every directory below" in full.stderr
    assert _commits(overlay) == [] and _commits(remote) == []


# The sealed tree is staged from its own sibling directory, so the scan covers it too
# (Codex 2.F1, 2026-12-20). The sibling here is a temp directory: no test reads the real one.
@pytest.mark.parametrize("check_only", [False, True], ids=["full_run", "check_nested"])
def test_nested_repo_in_sealed_tree_refuses(world, check_only):
    work, overlay, remote, tmp = world
    sealed = tmp / "sealed-home"
    inner = sealed / "data" / "project-background" / "sub" / "repo"
    inner.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(inner)], check=True)
    (inner / "note.md").write_text("n\n", encoding="utf-8")
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    args = ["--check-nested"] if check_only else []
    r = subprocess.run(
        ["bash", str(work / "tools" / "backup-data.sh"), *args], capture_output=True, text=True,
        cwd=str(tmp), env={**os.environ, "HOME": str(home), "SEALED_HOME": str(sealed)})
    assert r.returncode != 0, r.stdout + r.stderr
    assert "NESTED GIT REPO: data/project-background/sub/repo\n" in r.stderr, r.stderr
    assert _commits(overlay) == [] and _commits(remote) == []


def test_nothing_is_pushed_when_origin_is_not_the_configured_repo(world):
    """The other tests are the control: there the config names the same repo in another form."""
    _, overlay, _, tmp = world
    other = tmp / "public.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(other)], check=True)
    _git(overlay, "remote", "set-url", "origin", str(other))
    r = _backup(world)
    assert r.returncode != 0 and "Nothing was pushed" in r.stderr, r.stdout + r.stderr
    assert _commits(other) == [] and str(other) not in r.stdout + r.stderr
