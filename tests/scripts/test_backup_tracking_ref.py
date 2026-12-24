"""After a push, the overlay's refs/remotes/origin/master is the last commit the remote accepted.

git moves that ref on a push only when origin has a fetch refspec. An overlay whose origin
was set up without one kept no local proof that a push succeeded. These tests run the real
script against a throwaway work tree, overlay and bare remote, as test_backup_nested_repo does.
"""
import pytest
from test_backup_nested_repo import _backup, _git, world  # noqa: F401  (world is a fixture)

REFSPEC = "+refs/heads/*:refs/remotes/origin/*"
REF = "refs/remotes/origin/master"


@pytest.fixture
def bare_origin(world):  # noqa: F811
    """`git remote add` writes the refspec; this overlay has only the url."""
    _git(world[1], "config", "--unset-all", "remote.origin.fetch")
    assert _git(world[1], "config", "--get-all", "remote.origin.fetch") == []
    return world


def test_a_push_that_succeeds_moves_the_ref_and_a_rejected_one_does_not(bare_origin):
    work, overlay, remote, _ = bare_origin
    r = _backup(bare_origin)
    assert r.returncode == 0, r.stdout + r.stderr
    first = _git(remote, "rev-parse", "refs/heads/master")
    assert first and _git(overlay, "rev-parse", "--verify", "-q", REF) == first

    hook = remote / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    r = _backup(bare_origin)
    assert r.returncode != 0 and "the push failed" in r.stderr, r.stdout + r.stderr
    assert _git(overlay, "rev-parse", "refs/heads/master") != first, "the commit was made"
    assert _git(overlay, "rev-parse", REF) == first

    hook.unlink()
    assert _backup(bare_origin).returncode == 0
    assert _git(overlay, "rev-parse", REF) == _git(remote, "rev-parse", "refs/heads/master") != first


@pytest.mark.parametrize("before", [[], [REFSPEC], ["+refs/heads/x:refs/remotes/origin/x"]],
                         ids=["none", "already_there", "another_one"])
def test_the_refspec_is_added_once_and_others_are_kept(bare_origin, before):
    for spec in before:
        _git(bare_origin[1], "config", "--add", "remote.origin.fetch", spec)
    for _ in range(2):
        assert _backup(bare_origin).returncode == 0
    got = _git(bare_origin[1], "config", "--get-all", "remote.origin.fetch")
    assert got == before + ([] if REFSPEC in before else [REFSPEC])
