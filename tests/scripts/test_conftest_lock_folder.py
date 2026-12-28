"""tests/conftest.py: no test process leaves a lock file in the shared lock folder.

inbox_lock.py makes one permanent file per locked path. A test locks paths in a new temporary
folder on every run, so on 2026-12-27 the entry of ~/.cache/jobsearch-locks alone was 253 MB
and a listing of it did not end. Each case runs pytest in a throwaway repo with a copy of
conftest.py and inbox_lock.py and a home folder of its own; that home is "the real one" there.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
VAR = "JOBSEARCH_LOCK_DIR"

HEAD = """
import os, subprocess, sys
from pathlib import Path
TOOLS = str(Path(__file__).resolve().parents[1] / "tools")
LOCK = "import sys; sys.path.insert(0, %r); import inbox_lock as il\\nwith il.file_lock(%r): print(il.lock_path_for(%r).parent)"
def child(tmp_path, **kw):
    t = str(tmp_path / "t.md")
    r = subprocess.run([sys.executable, "-c", LOCK % (TOOLS, t, t)], capture_output=True, text=True, **kw)
    assert r.returncode == 0, r.stderr
    return Path(r.stdout.strip())
def lock_here(tmp_path):
    sys.path.insert(0, TOOLS)
    import inbox_lock
    with inbox_lock.file_lock(tmp_path / "t.md"):
        pass
"""


def _run(tmp_path, body, preset=None, extra=()):
    """(result, the shared folder, the temporary folder) of one inner pytest run."""
    repo, home, tmp = tmp_path / "repo", tmp_path / "home", tmp_path / "tmp"
    for d in (repo / "tests", repo / "tools", home, tmp):
        d.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "tests" / "conftest.py", repo / "tests")
    shutil.copy(REPO_ROOT / "tools" / "conftest_guard.py", repo / "tools")
    # A process without HOME asks the password file and gets the real home folder. This copy
    # answers with the case's home, so a failing case writes nothing into the real folder.
    lock = (REPO_ROOT / "tools" / "inbox_lock.py").read_text(encoding="utf-8")
    ask = 'os.path.expanduser("~")'
    assert lock.count(ask) == 1
    (repo / "tools" / "inbox_lock.py").write_text(
        lock.replace(ask, f'os.environ.get("HOME", {str(home)!r})'), encoding="utf-8")
    (repo / "tests" / "test_inner.py").write_text(HEAD + body, encoding="utf-8")
    shared = home / ".cache" / "jobsearch-locks"
    env = {k: v for k, v in os.environ.items() if k != VAR}
    env.update(HOME=str(home), TMPDIR=str(tmp))
    if preset is not None:
        env[VAR] = preset.format(shared=shared, tmp=tmp_path)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra,
                        str(repo / "tests" / "test_inner.py")],
                       cwd=repo, env=env, capture_output=True, text=True)
    return r, shared, tmp


# One row per way a test process, or a command it starts, comes to a lock.
KEPT_OUT = {
    "in the test process": "def test_a(tmp_path): lock_here(tmp_path)\n",
    "at import, before any fixture":
        "sys.path.insert(0, TOOLS)\nimport inbox_lock\nwith inbox_lock.file_lock(__file__): pass\n"
        "def test_a(): assert inbox_lock.ACQUISITION_LOG.parent == Path(os.environ['JOBSEARCH_LOCK_DIR'])\n",
    "child, inherited environment": "def test_a(tmp_path): child(tmp_path)\n",
    "child, copied environment": "def test_a(tmp_path): child(tmp_path, env={**os.environ, 'X': '1'})\n",
    "child, environment built from nothing":
        "def test_a(tmp_path): child(tmp_path, env={'PATH': '/usr/bin:/bin'})\n",
    "child, empty environment": "def test_a(tmp_path): child(tmp_path, env={})\n",
    "child, the variable taken out":
        "def test_a(tmp_path):\n    e = dict(os.environ); del e['JOBSEARCH_LOCK_DIR']; child(tmp_path, env=e)\n",
    "child, the variable empty":
        "def test_a(tmp_path): child(tmp_path, env={**os.environ, 'JOBSEARCH_LOCK_DIR': ''})\n",
    "child, after the test deletes the variable":
        "def test_a(tmp_path, monkeypatch):\n    monkeypatch.delenv('JOBSEARCH_LOCK_DIR'); child(tmp_path)\n",
    "child of Popen with a positional environment":
        "def test_a(tmp_path):\n    t = str(tmp_path / 't.md')\n"
        "    p = subprocess.Popen([sys.executable, '-c', LOCK % (TOOLS, t, t)], -1, None, None, None,\n"
        "                         None, None, True, False, None, {})\n    assert p.wait() == 0\n",
}


@pytest.mark.parametrize("body", KEPT_OUT.values(), ids=KEPT_OUT.keys())
def test_no_lock_file_reaches_the_shared_folder(tmp_path, body):
    r, shared, tmp = _run(tmp_path, body)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not shared.exists()
    assert not list(tmp.glob("jobsearch-test-locks-*")), "the run leaves its own folder behind"


OWN_FOLDER = {
    "its own lock folder": ("env={'JOBSEARCH_LOCK_DIR': str(tmp_path / 'l')}", "tmp_path / 'l'"),
    "its own home": ("env={'HOME': str(tmp_path)}", "tmp_path / '.cache' / 'jobsearch-locks'"),
}


@pytest.mark.parametrize("args, want", OWN_FOLDER.values(), ids=OWN_FOLDER.keys())
def test_a_child_with_a_place_of_its_own_keeps_it(tmp_path, args, want):
    r, shared, _ = _run(tmp_path, f"def test_a(tmp_path): assert child(tmp_path, {args}) == {want}\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not shared.exists()


def test_the_callers_environment_is_not_changed(tmp_path):
    r, _, _ = _run(tmp_path, "def test_a(tmp_path):\n    e = {'PATH': '/usr/bin:/bin'}\n"
                             "    child(tmp_path, env=e)\n    assert e == {'PATH': '/usr/bin:/bin'}\n")
    assert r.returncode == 0, r.stdout + r.stderr


FAILS = {
    "a lock taken there": "    lock_here(tmp_path)\n",
    "the refusal swallowed": "    try: lock_here(tmp_path)\n    except Exception: pass\n",
    "a plain file written there":
        "    try: open(Path.home() / '.cache' / 'jobsearch-locks' / 'x', 'w')\n    except Exception: pass\n",
}


@pytest.mark.parametrize("body", FAILS.values(), ids=FAILS.keys())
def test_a_test_that_opens_a_file_in_the_shared_folder_fails(tmp_path, body):
    r, shared, _ = _run(tmp_path, "def test_a(tmp_path, monkeypatch):\n"
                                  "    monkeypatch.delenv('JOBSEARCH_LOCK_DIR')\n" + body
                                  + "def test_b(): pass\n")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "test_a opened a file in the shared lock folder" in r.stdout
    assert "test_b opened" not in r.stdout
    assert not shared.exists() or not list(shared.iterdir())


@pytest.mark.parametrize("preset, kept", [("{tmp}/mine", True), ("{shared}", False), ("", False)])
def test_only_a_folder_that_is_not_the_shared_one_is_taken_over(tmp_path, preset, kept):
    r, shared, _ = _run(tmp_path, "def test_a(tmp_path): lock_here(tmp_path)\n", preset=preset)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not shared.exists()
    assert (tmp_path / "mine").is_dir() is kept
