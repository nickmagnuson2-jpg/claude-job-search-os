#!/usr/bin/env python3
"""tools/heavy_grant.py: the organizer's grant for one heavy job in one worktree (swarm
112926b S8; two recurring lessons: a heavy job started without the organizer's GO)."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "heavy_grant.py"
sys.path.insert(0, str(ROOT / "tools"))
import heavy_grant as hg  # noqa: E402

T0 = datetime(2026, 11, 29, 16, 0, tzinfo=timezone(timedelta(hours=-5)))


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A main checkout with one linked worktree, `wt`."""
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    (main / "f").write_text("x")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "c")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "b", str(wt))
    return main.resolve(), wt.resolve()


def _g(wt, kind="mutation", minutes=20, now=T0):
    return hg.grant(kind, wt, mem_free_pct=55, load1=3.2, by="org-x", minutes=minutes, now=now)


def test_a_grant_is_fresh_for_its_kind_and_worktree_until_it_expires(repo):
    main, wt = repo
    row = _g(wt)
    assert row["worktree"] == str(wt) and row["kind"] == "mutation"
    assert hg.fresh_grant("mutation", wt, now=T0 + timedelta(minutes=19)) == row
    assert hg.fresh_grant("mutation", wt, now=T0 + timedelta(minutes=20)) is None
    assert hg.fresh_grant("mutation", wt, now=T0 - timedelta(seconds=1)) is None


def test_a_grant_covers_only_its_kind(repo):
    _, wt = repo
    _g(wt, kind="mutation")
    assert hg.fresh_grant("suite", wt, now=T0 + timedelta(minutes=1)) is None


def test_a_grant_covers_only_its_worktree(repo):
    main, wt = repo
    _g(wt)
    assert hg.fresh_grant("mutation", main, now=T0 + timedelta(minutes=1)) is None


def test_a_subdirectory_of_the_worktree_is_the_same_worktree(repo):
    _, wt = repo
    (wt / "tools").mkdir()
    _g(wt)
    assert hg.fresh_grant("mutation", wt / "tools", now=T0 + timedelta(minutes=1))


def test_grants_land_in_the_main_checkout_whichever_worktree_writes(repo):
    main, wt = repo
    _g(wt)
    assert (main / hg.GRANTS).is_file()
    assert not (wt / hg.GRANTS).exists()


@pytest.mark.parametrize("kw,code", [
    ({"kind": "lint"}, "bad_kind"),
    ({"minutes": 0}, "bad_minutes"),
    ({"minutes": hg.MAX_MINUTES + 1}, "bad_minutes"),
    ({"mem_free_pct": 101}, "bad_reading"),
    ({"load1": -1.0}, "bad_reading"),
    ({"by": "  "}, "no_grantor"),
])
def test_grant_refuses_bad_input_and_writes_nothing(repo, kw, code):
    main, wt = repo
    args = {"kind": "suite", "mem_free_pct": 50, "load1": 1.0, "by": "org", "minutes": 20}
    args.update(kw)
    kind = args.pop("kind")
    with pytest.raises(hg.GrantError) as e:
        hg.grant(kind, wt, now=T0, **args)
    assert e.value.code == code
    assert not (main / hg.GRANTS).exists()


def test_a_malformed_line_never_grants(repo):
    main, wt = repo
    f = main / hg.GRANTS
    f.parent.mkdir(parents=True)
    f.write_text('{"kind": "suite", "worktree": "%s"}\nnot json\n[1]\n' % wt)
    assert hg.fresh_grant("suite", wt, now=T0) is None


def test_cli_grant_then_check(repo):
    _, wt = repo
    def run(*a):
        p = subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True,
                           cwd=str(wt))
        return p.returncode, json.loads(p.stdout)
    assert run("check", "--kind", "suite", "--worktree", str(wt))[0] == 1
    code, out = run("grant", "--kind", "suite", "--worktree", str(wt), "--mem-free", "48",
                    "--load1", "4.5", "--by", "org-x", "--minutes", "5")
    assert code == 0 and out["grant"]["mem_free_pct"] == 48
    code, out = run("check", "--kind", "suite", "--worktree", str(wt))
    assert code == 0 and out["granted"] is True
    code, out = run("list")
    assert code == 0 and len(out["in_force"]) == 1
    assert run("grant", "--kind", "suite", "--worktree", str(wt), "--mem-free", "48",
               "--load1", "4.5", "--by", "org-x", "--minutes", "0")[0] == 2
