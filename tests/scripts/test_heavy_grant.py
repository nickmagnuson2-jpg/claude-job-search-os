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


# --- Fable r2 F1 (P1, 2026-11-29): the gate is on only while the organizer says so ---------
# The heavy-job hook must not block the owner's own sessions outside a swarm (/standup runs
# mutation_sweep.py --targets). The organizer turns the gate on for a run, until a time.

def test_no_gate_file_means_the_gate_is_off(repo):
    _, wt = repo
    assert hg.gate_active(wt, now=T0) is False


def test_gate_on_until_a_time_then_off_after_it(repo):
    _, wt = repo
    hg.gate_on(wt, until=T0 + timedelta(hours=3), by="org-x", now=T0)
    assert hg.gate_active(wt, now=T0 + timedelta(hours=2, minutes=59)) is True
    assert hg.gate_active(wt, now=T0 + timedelta(hours=3)) is False


def test_gate_off_turns_it_off(repo):
    _, wt = repo
    hg.gate_on(wt, until=T0 + timedelta(hours=3), by="org-x", now=T0)
    hg.gate_off(wt, by="org-x", now=T0 + timedelta(minutes=5))
    assert hg.gate_active(wt, now=T0 + timedelta(minutes=6)) is False


def test_the_gate_lives_in_the_main_checkout(repo):
    main, wt = repo
    hg.gate_on(wt, until=T0 + timedelta(hours=1), by="org-x", now=T0)
    assert (main / hg.GATE).is_file() and hg.gate_active(main, now=T0) is True


def test_a_malformed_gate_file_is_on(repo):
    """Only heavy_grant writes the file, so a broken one means a run is in progress and
    something went wrong: refuse heavy jobs rather than wave them through."""
    main, wt = repo
    f = main / hg.GATE
    f.parent.mkdir(parents=True)
    f.write_text("not json")
    assert hg.gate_active(wt, now=T0) is True


@pytest.mark.parametrize("kw,code", [
    ({"until": T0 - timedelta(minutes=1)}, "bad_until"),
    ({"until": T0 + timedelta(hours=hg.MAX_GATE_HOURS, minutes=1)}, "bad_until"),
    ({"by": " "}, "no_grantor"),
])
def test_gate_on_refuses_bad_input(repo, kw, code):
    _, wt = repo
    args = {"until": T0 + timedelta(hours=1), "by": "org"}
    args.update(kw)
    with pytest.raises(hg.GrantError) as e:
        hg.gate_on(wt, now=T0, **args)
    assert e.value.code == code


def test_cli_gate_on_status_off(repo):
    _, wt = repo
    def run(*a):
        p = subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True,
                           cwd=str(wt))
        return p.returncode, json.loads(p.stdout)
    assert run("gate", "status")[1]["active"] is False
    code, out = run("gate", "on", "--hours", "2", "--by", "org-x")
    assert code == 0 and out["gate"]["by"] == "org-x"
    assert run("gate", "status")[1]["active"] is True
    assert run("gate", "off", "--by", "org-x")[0] == 0
    assert run("gate", "status")[1]["active"] is False


# --- Fable r2 F6 (P1, 2026-11-29): a job whose directory the hook cannot resolve ------------

def test_any_worktree_accepts_a_fresh_grant_of_the_kind_in_any_worktree(repo):
    main, wt = repo
    _g(wt)
    assert hg.fresh_grant("mutation", main, now=T0 + timedelta(minutes=1)) is None
    assert hg.fresh_grant("mutation", main, now=T0 + timedelta(minutes=1),
                          any_worktree=True) is not None
    assert hg.fresh_grant("suite", main, now=T0 + timedelta(minutes=1),
                          any_worktree=True) is None


# --- mutation survivors, job A 2026-11-29 (S8): each test below kills one -------------------

def test_grant_error_carries_its_message(repo):
    _, wt = repo
    with pytest.raises(hg.GrantError) as e:
        hg.grant("lint", wt, mem_free_pct=50, load1=1.0, by="org", now=T0)
    assert str(e.value) == "--kind must be one of suite, mutation"


def test_main_checkout_outside_a_repo_is_not_a_repo(tmp_path):
    with pytest.raises(hg.GrantError) as e:
        hg.main_checkout(tmp_path)
    assert e.value.code == "not_a_repo"


def test_read_grants_skips_a_malformed_line_without_repeating_the_previous_row(repo):
    main, wt = repo
    f = main / hg.GRANTS
    f.parent.mkdir(parents=True)
    f.write_text('{"kind": "suite"}\nnot json\n{"kind": "mutation"}\n')
    assert [r["kind"] for r in hg.read_grants(wt)] == ["suite", "mutation"]


def test_of_two_fresh_grants_the_later_expiry_wins(repo):
    _, wt = repo
    _g(wt, minutes=10)
    long = _g(wt, minutes=30, now=T0 + timedelta(minutes=1))
    _g(wt, minutes=15, now=T0 + timedelta(minutes=2))
    assert hg.fresh_grant("mutation", wt, now=T0 + timedelta(minutes=3)) == long


def test_grant_refuses_a_worktree_that_does_not_exist(repo):
    main, wt = repo
    with pytest.raises(hg.GrantError) as e:
        hg.grant("suite", wt / "nope", mem_free_pct=50, load1=1.0, by="org", now=T0)
    assert e.value.code == "no_worktree"
    assert not (main / hg.GRANTS).exists()


def test_gate_off_refuses_a_blank_organizer(repo):
    """gate_off IF_FALSE 245fcffc (rerun on 77b5fad2): turning the gate off names who did it,
    as turning it on does; a blank --by is refused and the gate stays on."""
    _, wt = repo
    hg.gate_on(wt, until=T0 + timedelta(hours=1), by="org-x", now=T0)
    with pytest.raises(hg.GrantError) as e:
        hg.gate_off(wt, by="  ", now=T0 + timedelta(minutes=1))
    assert e.value.code == "no_grantor"
    assert hg.gate_active(wt, now=T0 + timedelta(minutes=2)) is True
