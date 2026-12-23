#!/usr/bin/env python3
"""tools/heavy_grant.py: the organizer's grant for one heavy job in one worktree (swarm
112926b S8; two recurring lessons: a heavy job started without the organizer's GO)."""
import contextlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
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


# --- the cap and release (swarm 122226 S8): at most MAX_CONCURRENT of a kind in force --------

@pytest.fixture
def wts(repo):
    """Four linked worktrees of one repository."""
    main, wt = repo
    out = [wt]
    for n in ("c", "d", "e"):
        w = main.parent / f"wt-{n}"
        _git(main, "worktree", "add", "-q", "-b", n, str(w))
        out.append(w.resolve())
    return out


def _rows(wt):
    return hg.grants_file(wt).read_text(encoding="utf-8").splitlines()


def test_the_cap_is_two():
    """The owner's limit: 2 suites and 2 mutation runs on the machine at once."""
    assert hg.MAX_CONCURRENT == 2


@pytest.mark.parametrize("kind", hg.KINDS)
def test_the_grant_past_the_cap_is_refused_and_names_the_holders(wts, kind):
    for w in wts[:2]:
        _g(w, kind=kind)
    before = _rows(wts[0])
    with pytest.raises(hg.GrantError) as e:
        _g(wts[2], kind=kind, now=T0 + timedelta(minutes=1))
    assert e.value.code == "cap_reached"
    assert str(wts[0]) in str(e.value) and str(wts[1]) in str(e.value)
    assert _rows(wts[0]) == before


def test_the_cap_counts_each_kind_on_its_own(wts):
    for w in wts[:2]:
        _g(w, kind="mutation")
    assert _g(wts[2], kind="suite")["kind"] == "suite"


def test_an_expired_grant_frees_its_slot(wts):
    _g(wts[0], minutes=10)
    _g(wts[1], minutes=30)
    with pytest.raises(hg.GrantError):
        _g(wts[2], now=T0 + timedelta(minutes=9))
    assert _g(wts[2], now=T0 + timedelta(minutes=10))


def test_a_second_grant_for_a_worktree_that_holds_one_is_the_same_slot(wts):
    """A restart, or more minutes for a long run, is not a third run, cap full or not."""
    _g(wts[0])
    _g(wts[0], now=T0 + timedelta(minutes=1))
    _g(wts[1], now=T0 + timedelta(minutes=2))
    assert _g(wts[0], now=T0 + timedelta(minutes=3))
    with pytest.raises(hg.GrantError):
        _g(wts[2], now=T0 + timedelta(minutes=4))


def test_release_ends_every_grant_of_that_kind_and_worktree_and_frees_the_slot(wts):
    _g(wts[0], minutes=60)
    _g(wts[0], minutes=90, now=T0 + timedelta(minutes=1))
    _g(wts[0], kind="suite", minutes=60)
    _g(wts[1], minutes=60)
    row = hg.release("mutation", wts[0], by=" org-x ", now=T0 + timedelta(minutes=5))
    assert row == {"kind": "mutation", "worktree": str(wts[0]), "by": "org-x",
                   "released_at": (T0 + timedelta(minutes=5)).isoformat(timespec="seconds")}
    later = T0 + timedelta(minutes=6)
    assert hg.fresh_grant("mutation", wts[0], now=later) is None
    assert hg.fresh_grant("suite", wts[0], now=later)
    assert hg.fresh_grant("mutation", wts[1], now=later)
    assert _g(wts[2], now=later)


def test_a_grant_after_a_release_is_in_force(wts):
    """Same second as the release: file order decides, not the clock."""
    _g(wts[0])
    hg.release("mutation", wts[0], by="org-x", now=T0)
    new = _g(wts[0], minutes=30)
    assert hg.fresh_grant("mutation", wts[0], now=T0 + timedelta(minutes=1)) == new


@pytest.mark.parametrize("kw,code", [
    ({"kind": "lint"}, "bad_kind"),
    ({"by": "  "}, "no_grantor"),
    ({"kind": "suite"}, "no_grant"),           # held for the other kind only
    ({"held_by_another": True}, "no_grant"),   # held by another worktree only
])
def test_release_refuses_bad_input_and_writes_nothing(wts, kw, code):
    _g(wts[0])
    before = _rows(wts[0])
    where = wts[1] if kw.get("held_by_another") else wts[0]
    with pytest.raises(hg.GrantError) as e:
        hg.release(kw.get("kind", "mutation"), where, by=kw.get("by", "org-x"),
                   now=T0 + timedelta(minutes=1))
    assert e.value.code == code
    assert _rows(wts[0]) == before
    assert hg.fresh_grant("mutation", wts[0], now=T0 + timedelta(minutes=2))


def test_a_removed_worktree_can_still_be_released(wts):
    main = hg.main_checkout(wts[0])
    _g(wts[0])
    _git(main, "worktree", "remove", "--force", str(wts[0]))
    hg.release("mutation", wts[0], by="org-x", repo=main, now=T0 + timedelta(minutes=1))
    assert hg.in_force(main, "mutation", now=T0 + timedelta(minutes=2)) == []


def test_grants_asked_for_at_once_cannot_both_take_the_last_slot(wts):
    _g(wts[0])

    def take(w):
        try:
            return _g(w)["worktree"]
        except hg.GrantError as e:
            return e.code
    with ThreadPoolExecutor(3) as ex:
        got = list(ex.map(take, wts[1:]))
    assert got.count("cap_reached") == 2, got


def test_the_count_is_read_while_the_lock_is_held(wts, monkeypatch):
    real_lock, real_in_force, held, seen = hg.file_lock, hg.in_force, [], []

    @contextlib.contextmanager
    def lock(f, *a, **k):
        with real_lock(f, *a, **k):
            held.append(1)
            try:
                yield
            finally:
                held.pop()

    def in_force(*a, **k):
        seen.append(bool(held))
        return real_in_force(*a, **k)
    monkeypatch.setattr(hg, "file_lock", lock)
    monkeypatch.setattr(hg, "in_force", in_force)
    _g(wts[0])
    hg.release("mutation", wts[0], by="org-x", now=T0 + timedelta(minutes=1))
    assert seen == [True, True]


def _clock_moves_while_waiting(monkeypatch, meanwhile):
    """The next caller waits for the lock; `meanwhile` runs 170 ms later, in the next second."""
    clock, real, waiting = [T0 + timedelta(milliseconds=850)], hg.file_lock, [True]

    @contextlib.contextmanager
    def lock(f, *a, **k):
        if waiting:
            waiting.clear()
            clock[0] += timedelta(milliseconds=170)
            meanwhile()
            clock[0] += timedelta(milliseconds=80)
        with real(f, *a, **k):
            yield
    monkeypatch.setattr(hg, "_now", lambda: clock[0])
    monkeypatch.setattr(hg, "file_lock", lock)


def _live(w):
    return hg.grant("mutation", w, mem_free_pct=48, load1=4.5, by="org-x")


def test_a_grant_written_while_another_waits_for_the_lock_is_counted(wts, monkeypatch):
    """Rows hold whole seconds. A clock read before the wait put the other grant in the
    future, so it was not counted and a third run was granted (review round 2)."""
    _g(wts[0])
    _clock_moves_while_waiting(monkeypatch, lambda: _live(wts[1]))
    with pytest.raises(hg.GrantError) as e:
        _live(wts[2])
    assert e.value.code == "cap_reached"
    assert len(_rows(wts[0])) == 2


def test_a_grant_written_while_a_release_waits_for_the_lock_is_released(wts, monkeypatch):
    _clock_moves_while_waiting(monkeypatch, lambda: _live(wts[0]))
    hg.grants_file(wts[0]).parent.mkdir(parents=True, exist_ok=True)
    row = hg.release("mutation", wts[0], by="org-x")
    assert row["released_at"] == (T0 + timedelta(seconds=1)).isoformat(timespec="seconds")
    assert hg.in_force(wts[0], "mutation") == []


def test_cli_cap_release_and_list(repo):
    main, wt = repo
    other = main.parent / "wt-z"
    _git(main, "worktree", "add", "-q", "-b", "z", str(other))

    def run(*a):
        p = subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True,
                           cwd=str(main))
        return p.returncode, json.loads(p.stdout)

    def g(w):
        return run("grant", "--kind", "suite", "--worktree", str(w), "--mem-free", "48",
                   "--load1", "4.5", "--by", "org-x")
    assert g(wt)[0] == 0 and g(other)[0] == 0
    code, out = g(main)
    assert code == 2 and out["code"] == "cap_reached"
    assert len(run("list")[1]["in_force"]) == 2
    code, out = run("release", "--kind", "suite", "--worktree", str(wt), "--by", "org-x")
    assert code == 0 and out["released"]["worktree"] == str(wt)
    assert [r["worktree"] for r in run("list")[1]["in_force"]] == [str(other.resolve())]
    assert g(main)[0] == 0
