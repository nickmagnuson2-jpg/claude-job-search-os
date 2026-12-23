"""C5 (design 120426, swarm 120426c S1): land_branch --merge-push --dry-run --suite runs each
branch's missing per-branch suite itself, the push line's main step, and overnight-brief rule 10's
one command. A file of its own so a mutant on these lines is killed in seconds, not by the 175 s
test_land_branch.py (S1 19:21, org ruling)."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import land_branch as lb  # noqa: E402
# One set of repo fixtures and helpers, imported (as test_brief_write imports test_launch_swarm).
from test_land_branch import (  # noqa: E402,F401
    held, mp, ready_branch, repo, run_mp, sh,
)

TEMPLATE = Path(__file__).resolve().parents[2] / "framework" / "templates" / "overnight-brief.md"


# ---------------------------------------------------------------- C5: per-branch suites
# land_branch --merge-push --dry-run --suite runs every branch's missing per-branch suite itself,
# at most min(capacity_probe slots, --jobs) at once, and holds a branch whose merged tree has
# no PASS row before the chain is built (design 120426 C5, swarm 120426c S1).

BRANCH_SUITE_STUB = r'''import json, os, signal, sys, time
a = sys.argv[1:]
if a[:1] == ["run"] and "--branch" in a and os.environ.get("LB_ENV_FILE"):
    open(os.environ["LB_ENV_FILE"], "a").write(json.dumps(
        {k: os.environ.get(k) for k in ("PYTHONIOENCODING", "CODEX_VERIFY_WAIVE")}) + "\n")
if a and a[0] == "run" and os.environ.get("LB_IGNORE_TERM"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if a == ["run", "--help"]:
    print("options:\n  --wait WAIT"); sys.exit(0)
log = os.environ["LB_ARGV_LOG"]
open(log, "a").write(json.dumps(["suite", *a]) + "\n")
tips = json.loads(os.environ.get("LB_TIPS", "{}"))          # tip -> branch name
passed = os.environ["LB_PASS_FILE"]
def has_pass(b):
    return os.path.exists(passed) and b in open(passed).read().split()
if a[0] == "check":
    b = tips.get(a[a.index("--tip") + 1], "?")
    sys.exit(0 if has_pass(b) else 1)
if a[0] == "status":
    b = a[a.index("--branch") + 1]
    sys.exit(1 if b in os.environ.get("LB_HELD", "").split(",") else 0)
b = a[a.index("--branch") + 1]
if b not in tips.values():                  # the chain run: --branch is the chain tip sha
    print(json.dumps({"status": "ok"})); sys.exit(0)
gf = os.environ.get("LB_GRANTS_FILE")
granted = bool(gf and os.path.exists(gf) and b in open(gf).read())
open(os.environ["LB_TIMES"], "a").write(json.dumps(
    {"b": b, "ev": "start", "t": time.time(), "pid": os.getpid(), "granted": granted}) + "\n")
time.sleep(float(os.environ.get("LB_SLEEP", "0.6")))
open(os.environ["LB_TIMES"], "a").write(json.dumps({"b": b, "ev": "end", "t": time.time()}) + "\n")
reused = {"reused": True} if b in os.environ.get("LB_REUSED", "").split(",") else {}
if b in os.environ.get("LB_FAIL", "").split(","):
    print(json.dumps({"status": "error", "code": "tests_failed", **reused})); sys.exit(1)
if b not in os.environ.get("LB_NO_ROW", "").split(","):
    open(passed, "a").write(b + "\n")
print(json.dumps({"status": "ok", "recorded": True, **reused})); sys.exit(0)
'''


@pytest.fixture
def bs(tmp_path, monkeypatch):
    """A tools dir with the per-branch stub, and the env it reads."""
    tools = tmp_path / "bs-tools"
    tools.mkdir()
    (tools / "suite_record.py").write_text(BRANCH_SUITE_STUB)
    monkeypatch.setenv("LB_ARGV_LOG", str(tmp_path / "bs-argv.log"))
    monkeypatch.setenv("LB_PASS_FILE", str(tmp_path / "passed.txt"))
    monkeypatch.setenv("LB_TIMES", str(tmp_path / "times.jsonl"))
    for k in ("LB_HELD", "LB_FAIL", "LB_NO_ROW", "LB_GRANTS_FILE", "LB_SLEEP", "LB_ENV_FILE",
              "LB_IGNORE_TERM", "LB_REUSED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    # No real heavy-job gate in these tests unless a row turns it on.
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)
    wt = tmp_path / "wt"
    wt.mkdir()
    return {"tools": tools, "tmp": tmp_path, "wt": wt}


def _todo(bs, names, monkeypatch):
    tips = {f"{i:040x}": n for i, n in enumerate(names, 1)}
    monkeypatch.setenv("LB_TIPS", json.dumps(tips))
    return {n: (t, str(bs["wt"])) for t, n in tips.items()}


def _times(bs):
    f = bs["tmp"] / "times.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _max_overlap(rows):
    ev = sorted((r["t"], 1 if r["ev"] == "start" else -1) for r in rows)
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def _argv(bs):
    f = bs["tmp"] / "bs-argv.log"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _bounded(fn, secs=20):
    """Run fn in a daemon thread; fail (never hang) when it does not return within secs. Every
    start_branch_suites call here goes through it, so a mutant that never leaves the loop
    (lines 219, 230, 250 timed out on 2116665f) fails the first test it reaches."""
    import threading
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as e:    # noqa: BLE001 - re-raised in the test thread
            box["error"] = e
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(secs)
    assert not t.is_alive(), f"start_branch_suites did not return within {secs} s"
    if "error" in box:
        raise box["error"]
    return box["value"]


def _run_bs(bs, todo, slots=2, jobs=3, **kw):
    return _bounded(lambda: lb.start_branch_suites(
        bs["tmp"], bs["tools"] / "suite_record.py", "b" * 40, todo, jobs,
        reading={"slots": slots, "mem_free_pct": 60, "load1": 1.0}, **kw))


# (slots, jobs, expected peak): the peak is min(slots, jobs), never a literal 3 (2515.F1).
@pytest.mark.parametrize("slots,jobs,peak", [(2, 3, 2), (1, 3, 1), (2, 1, 1), (3, 3, 3)])
def test_branch_suites_run_at_once_up_to_the_slot_count(bs, monkeypatch, slots, jobs, peak):
    todo = _todo(bs, ["a", "b", "c"], monkeypatch)
    res = _run_bs(bs, todo, slots=slots, jobs=jobs)
    assert {b: r["state"] for b, r in res.items()} == dict.fromkeys("abc", "started")
    assert all(r["hold"] is None and r["rc"] == 0 for r in res.values())
    rows = _times(bs)
    assert sorted(r["b"] for r in rows if r["ev"] == "start") == ["a", "b", "c"]
    assert _max_overlap(rows) == peak


# One row per outcome of a branch: (env, expected state, held?, started?)
@pytest.mark.parametrize("env,state,held,started", [
    ({}, "started", False, True),
    ({"LB_FAIL": "a"}, "failed", True, True),
    ({"LB_NO_ROW": "a"}, "started", True, True),      # exit 0 but no PASS row
    ({"LB_HELD": "a"}, "held", True, False),          # its lock is held: never started
])
def test_branch_suite_outcome_table(bs, monkeypatch, env, state, held, started):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    todo = _todo(bs, ["a"], monkeypatch)
    r = _run_bs(bs, todo)["a"]
    assert r["state"] == state
    assert bool(r["hold"]) is held
    assert any(x["b"] == "a" for x in _times(bs)) is started


def test_branch_with_a_pass_row_starts_no_suite(bs, monkeypatch):
    (bs["tmp"] / "passed.txt").write_text("a\n")
    todo = _todo(bs, ["a", "b"], monkeypatch)
    res = _run_bs(bs, todo)
    assert res["a"]["state"] == "skipped" and res["a"]["hold"] is None
    assert res["b"]["state"] == "started"
    assert [x["b"] for x in _times(bs) if x["ev"] == "start"] == ["b"]


def test_no_slots_starts_nothing_and_holds_each(bs, monkeypatch):
    todo = _todo(bs, ["a", "b"], monkeypatch)
    res = _run_bs(bs, todo, slots=0)
    assert {r["state"] for r in res.values()} == {"held"}
    assert all("capacity_probe gives 0 slot(s)" in r["hold"] for r in res.values())
    assert _times(bs) == []


def test_branch_suite_argv_is_the_chain_argv_on_the_given_base(bs, monkeypatch):
    todo = _todo(bs, ["a"], monkeypatch)
    _run_bs(bs, todo)
    tool = bs["tools"] / "suite_record.py"
    runs = [x for x in _argv(bs) if x[:2] == ["suite", "run"]]
    assert runs == [["suite", *lb.suite_run_argv(tool, "a", "b" * 40, bs["tmp"])[2:]]]
    checks = [x for x in _argv(bs) if x[:2] == ["suite", "check"]]
    assert checks and all(x[-2:] == ["--base", "b" * 40] for x in checks)
    status = [x for x in _argv(bs) if x[:2] == ["suite", "status"]]
    assert status == [["suite", "status", "--branch", "a", "--repo-root", str(bs["tmp"])]]


@pytest.mark.parametrize("gate", [True, False])
def test_heavy_gate_on_writes_a_grant_before_each_start(bs, monkeypatch, gate):
    import heavy_grant as hg
    rows = []
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: gate)
    gfile = bs["tmp"] / "grants.txt"
    monkeypatch.setenv("LB_GRANTS_FILE", str(gfile))

    def grant(kind, wt, **kw):
        rows.append((kind, wt, kw))
        with gfile.open("a") as f:
            f.write(kw["note"] + "\n")
        return {}
    monkeypatch.setattr(hg, "grant", grant)
    todo = _todo(bs, ["a", "b"], monkeypatch)
    _run_bs(bs, todo)
    starts = [x for x in _times(bs) if x["ev"] == "start"]
    assert len(starts) == 2
    assert all(s["granted"] is gate for s in starts)
    assert len(rows) == (2 if gate else 0)
    assert all(k == "suite" and w == str(bs["wt"]) and kw["mem_free_pct"] == 60
               and kw["load1"] == 1.0 for k, w, kw in rows)


def test_a_grant_that_cannot_be_written_starts_nothing(bs, monkeypatch):
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: True)

    def refuse(*a, **k):
        raise hg.GrantError("bad_reading", "no")
    monkeypatch.setattr(hg, "grant", refuse)
    r = _run_bs(bs, _todo(bs, ["a"], monkeypatch))["a"]
    assert r["state"] == "held" and "grant was not written" in r["hold"]
    assert _times(bs) == []


def test_interrupt_stops_every_child_and_records_it(bs, monkeypatch):
    monkeypatch.setenv("LB_SLEEP", "30")
    todo = _todo(bs, ["a", "b"], monkeypatch)
    calls = []

    def interrupt():
        calls.append(1)
        if len(calls) == 11:          # one interrupt, as Ctrl-C sends
            raise KeyboardInterrupt
        lb.time.sleep(0.05)
    monkeypatch.setattr(lb, "poll_sleep", interrupt)
    out = {}
    with pytest.raises(KeyboardInterrupt):
        _run_bs(bs, todo, out=out)
    assert {b: (r["state"], r["code"]) for b, r in out.items()} == \
        {"a": ("failed", "interrupted"), "b": ("failed", "interrupted")}
    starts = [x for x in _times(bs) if x["ev"] == "start"]
    assert len(starts) == 2 and not [x for x in _times(bs) if x["ev"] == "end"]
    for s in starts:                  # the child is gone, so its suite lock is released
        with pytest.raises(ProcessLookupError):
            os.kill(s["pid"], 0)


# ---- each surviving or timed-out mutant of the 2116665f run gets a row here (S1 22:02 handoff)

# suite_code: the code of the LAST JSON line; a trailing non-JSON line is skipped.
@pytest.mark.parametrize("text,code", [
    ('{"code": "tests_failed"}\nTraceback: not json', "tests_failed"),
    ('{"code": "suite_locked"}', "suite_locked"),
    ('{"status": "ok"}', None),
    ('[1, 2]', None),
    ("no json at all", None),
    ("", None),
])
def test_suite_code_table(text, code):
    assert lb.suite_code(text) == code


# capacity_reading: the probe's empty memory reading is None (0 slots), never int("").
@pytest.mark.parametrize("mem,load,want_mem,want_slots", [
    ("", "1.50", None, 0),
    ("60", "1.50", 60, 2),
    ("30", "1.50", 30, 1),
    ("60", "12.0", 60, 1),
])
def test_capacity_reading_table(monkeypatch, mem, load, want_mem, want_slots):
    import capacity_probe as cp
    monkeypatch.setattr(cp, "sample", lambda readings, gap: {
        "mem_free_min_pct": mem, "load1": load})
    r = lb.capacity_reading()
    assert r == {"mem_free_pct": want_mem, "load1": float(load), "slots": want_slots}


def test_all_skipped_returns_before_reading_capacity(bs, monkeypatch):
    (bs["tmp"] / "passed.txt").write_text("a\nb\n")
    todo = _todo(bs, ["a", "b"], monkeypatch)

    def no_probe():
        raise AssertionError("capacity probed with nothing to start")
    monkeypatch.setattr(lb, "capacity_reading", no_probe)
    res = _bounded(lambda: lb.start_branch_suites(bs["tmp"], bs["tools"] / "suite_record.py",
                                                  "b" * 40, todo, 3))
    assert {b: r["state"] for b, r in res.items()} == {"a": "skipped", "b": "skipped"}


# The child's environment: PYTHONIOENCODING utf-8 when the parent has none, the parent's own
# value when it has one, and no waiver variable ever.
@pytest.mark.parametrize("parent,child", [(None, "utf-8"), ("latin-1", "latin-1")])
def test_child_env_encoding_and_no_waiver(bs, monkeypatch, parent, child):
    if parent is None:
        monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    else:
        monkeypatch.setenv("PYTHONIOENCODING", parent)
    monkeypatch.setenv("CODEX_VERIFY_WAIVE", "1")
    monkeypatch.setenv("LB_ENV_FILE", str(bs["tmp"] / "env.jsonl"))
    _run_bs(bs, _todo(bs, ["a"], monkeypatch))
    rows = [json.loads(x) for x in (bs["tmp"] / "env.jsonl").read_text().splitlines()]
    assert rows == [{"PYTHONIOENCODING": child, "CODEX_VERIFY_WAIVE": None}]


# SUITE_RUN_S: a run past it is killed and failed within seconds; a run under it is not.
@pytest.mark.parametrize("run_s,sleep,state,killed", [
    (0.3, "5", "failed", True),
    (5.0, "0.1", "started", False),
])
def test_run_past_the_limit_is_killed(bs, monkeypatch, run_s, sleep, state, killed):
    import time as _t
    monkeypatch.setattr(lb, "SUITE_RUN_S", run_s)
    monkeypatch.setenv("LB_SLEEP", sleep)
    t0 = _t.monotonic()
    r = _run_bs(bs, _todo(bs, ["a"], monkeypatch))["a"]
    took = _t.monotonic() - t0
    assert r["state"] == state
    if killed:
        assert r["rc"] == -9 and took < 4
        assert not [x for x in _times(bs) if x["ev"] == "end"]
    else:
        assert r["rc"] == 0


def _track_logs(monkeypatch):
    """Every log handle start_branch_suites opens (Path.open on a .log in its temp dir)."""
    import pathlib
    opened = []
    real = pathlib.Path.open

    def tracking(self, *a, **k):
        fh = real(self, *a, **k)
        mode = a[0] if a else k.get("mode", "r")
        if self.suffix == ".log" and "land-branch-suites-" in str(self) and "w" in mode:
            opened.append(fh)
        return fh
    monkeypatch.setattr(pathlib.Path, "open", tracking)
    return opened


def test_each_log_handle_is_closed_when_its_run_ends(bs, monkeypatch):
    opened = _track_logs(monkeypatch)
    _run_bs(bs, _todo(bs, ["a", "b"], monkeypatch))
    assert len(opened) == 2 and all(fh.closed for fh in opened)


# rc 0 with "reused": true is reused; rc 1 is failed whatever the payload says.
@pytest.mark.parametrize("env,state", [
    ({"LB_REUSED": "a"}, "reused"),
    ({"LB_REUSED": "a", "LB_FAIL": "a"}, "failed"),
    ({}, "started"),
])
def test_reused_state_table(bs, monkeypatch, env, state):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert _run_bs(bs, _todo(bs, ["a"], monkeypatch))["a"]["state"] == state


def test_the_poll_loop_sleeps_through_its_seam_for_the_poll_interval(bs, monkeypatch):
    slept, polls = [], []
    real = lb.poll_sleep
    monkeypatch.setattr(lb, "poll_sleep", lambda: polls.append(1) or lb.time.sleep(0.05))
    _run_bs(bs, _todo(bs, ["a"], monkeypatch))
    assert polls
    monkeypatch.setattr(lb.time, "sleep", slept.append)
    real()
    assert lb.SUITE_POLL_S in slept


def test_no_poll_sleep_when_nothing_is_running(bs, monkeypatch):
    """Every branch held at its lock: nothing ever runs, so the loop never sleeps. The seam is
    the loop's own: patching time.sleep counted other threads' sleeps in a full suite run."""
    monkeypatch.setenv("LB_HELD", "a,b")
    calls = []
    monkeypatch.setattr(lb, "poll_sleep", lambda: calls.append(1))
    res = _run_bs(bs, _todo(bs, ["a", "b"], monkeypatch))
    assert {r["state"] for r in res.values()} == {"held"}
    assert calls == []


def test_interrupt_kills_a_child_that_ignores_sigterm(bs, monkeypatch):
    """SIGTERM ignored: after the (shortened) 30 s wait the child is killed and reaped, so its
    rc is the kill's and its log handle is closed."""
    import time as _t
    monkeypatch.setenv("LB_SLEEP", "4")
    monkeypatch.setenv("LB_IGNORE_TERM", "1")
    opened = _track_logs(monkeypatch)
    real_wait = subprocess.Popen.wait

    def short_wait(self, timeout=None):
        return real_wait(self, timeout=0.5 if timeout == 30 else timeout)
    monkeypatch.setattr(subprocess.Popen, "wait", short_wait)

    def interrupt():
        deadline = _t.monotonic() + 5     # SIGTERM only once the child has set SIG_IGN
        while _t.monotonic() < deadline and not [x for x in _times(bs) if x["ev"] == "start"]:
            _t.sleep(0.02)
        raise KeyboardInterrupt
    monkeypatch.setattr(lb, "poll_sleep", interrupt)
    out = {}
    t0 = _t.monotonic()
    with pytest.raises(KeyboardInterrupt):
        _run_bs(bs, _todo(bs, ["a"], monkeypatch), out=out)
    assert _t.monotonic() - t0 < 3.5
    assert out["a"]["code"] == "interrupted" and out["a"]["rc"] == -9
    assert len(opened) == 1 and opened[0].closed
    (start,) = [x for x in _times(bs) if x["ev"] == "start"]
    with pytest.raises(ProcessLookupError):
        os.kill(start["pid"], 0)


# The loop ends: no slots (held at once), one slot (one at a time), finished children.
@pytest.mark.parametrize("slots,state,peak", [(0, "held", 0), (1, "started", 1),
                                              (2, "started", 2)])
def test_loop_always_returns(bs, monkeypatch, slots, state, peak):
    monkeypatch.setenv("LB_SLEEP", "0.2")
    todo = _todo(bs, ["a", "b"], monkeypatch)
    res = _run_bs(bs, todo, slots=slots)
    assert {r["state"] for r in res.values()} == {state}
    assert _max_overlap(_times(bs)) == peak


# Killed by test_land_branch.py in the hand check (line 1750, 2507.F1); collected here too so
# the C5-only mutation run sees the kill.
from test_land_branch import test_verify_landed_short_write_says_partly_written  # noqa: E402,F401,E501


def test_no_second_reuse_key_is_built():
    """One definition: suite_record.reuse_key is the only key; land_branch never calls it or
    builds its own."""
    src = (Path(lb.__file__)).read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
    assert not re.search(r"reuse_key\s*\(", code)
    assert code.count("def start_branch_suites(") == 1


# ---- the merge-push integration: a branch whose per-branch suite fails is never chained

def _install_branch_stub(mp, monkeypatch):
    (mp["root"] / "tools" / "suite_record.py").write_text(BRANCH_SUITE_STUB)
    sh(mp["root"], "commit", "-qam", "checkers: per-branch stub")
    sh(mp["root"], "update-ref", "refs/remotes/origin/main", sh(mp["root"], "rev-parse", "HEAD"))
    mp["base"] = sh(mp["root"], "rev-parse", "HEAD")
    monkeypatch.setenv("LB_PASS_FILE", str(mp["tmp"] / "passed.txt"))
    monkeypatch.setenv("LB_TIMES", str(mp["tmp"] / "times.jsonl"))
    monkeypatch.setenv("LB_SLEEP", "0.1")
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    monkeypatch.setattr(lb, "capacity_reading",
                        lambda: {"slots": 2, "mem_free_pct": 60, "load1": 1.0})
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)


@pytest.mark.parametrize("failing", ["one", "two"])
def test_mp_branch_whose_own_suite_fails_is_held_even_when_the_chain_passes(
        mp, monkeypatch, failing):
    _install_branch_stub(mp, monkeypatch)
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    _, t2 = ready_branch(mp, "two", {"two.py": "y = 2\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({t1: "one", t2: "two"}))
    monkeypatch.setenv("LB_FAIL", failing)
    rep = run_mp(mp, ["one", "two"])
    other = "two" if failing == "one" else "one"
    assert rep["ok"], rep                                   # the chain suite passed
    assert [b["branch"] for b in rep["built"]] == [other]
    assert rep["branch_suites"][failing]["state"] == "failed"
    assert rep["branch_suites"][other]["state"] == "started"
    tip = t1 if failing == "one" else t2
    assert tip not in rep["push_line"] and not any(tip in c for c in rep["commands"])
    reasons = held(rep)[failing]
    assert "has no PASS row" in reasons[0]
    if failing == "one":            # first in merge order: says the rest chained without it
        assert reasons[1] == "held before the chain was built: two chained without it"
    else:
        assert len(reasons) == 1
    assert rep["not_ready"] == [{"branch": failing, "first_refusal": reasons[0]}]
    text = lb.render_merge_push(rep)
    assert f"SUITE  {failing}  failed (rc 1)" in text and f"HELD   {failing}" in text


def test_mp_per_branch_suites_overlap_then_chain(mp, monkeypatch):
    _install_branch_stub(mp, monkeypatch)
    tips = {}
    for n in ("one", "two", "three"):
        tips[ready_branch(mp, n, {f"{n}.py": "x = 1\n"})[1]] = n
    monkeypatch.setenv("LB_TIPS", json.dumps(tips))
    monkeypatch.setenv("LB_SLEEP", "0.6")
    rep = run_mp(mp, ["one", "two", "three"])
    assert rep["ok"], rep
    assert [b["branch"] for b in rep["built"]] == ["one", "two", "three"]
    assert _max_overlap([json.loads(x) for x in
                         (mp["tmp"] / "times.jsonl").read_text().splitlines()]) == 2
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    runs = [a for a in argv if a[:2] == ["suite", "run"]]
    # three per-branch runs on GitHub main's sha, then the chain run last
    assert [a[a.index("--branch") + 1] for a in runs[:3]].count("one") == 1
    assert all(a[a.index("--base") + 1] == mp["base"] for a in runs)
    assert runs[-1][runs[-1].index("--branch") + 1] == rep["chain_tip"]


def test_mp_real_run_and_no_suite_runs_start_no_branch_suite(mp, monkeypatch):
    _install_branch_stub(mp, monkeypatch)
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({t1: "one"}))
    rep = run_mp(mp, ["one"], want_suite=False)
    assert rep["branch_suites"] == {}
    assert not (mp["tmp"] / "times.jsonl").exists()


@pytest.mark.parametrize("argv,rc,err", [
    (["--jobs", "0"], 2, "--jobs must be at least 1"),
    (["--jobs", "-1"], 2, "--jobs must be at least 1"),
    (["--jobs", "x"], 2, None),                      # argparse's own type error
])
def test_cli_jobs_must_be_a_positive_int(mp, capsys, argv, rc, err):
    assert lb.main(["one", "--merge-push", "--dry-run", "--suite", *argv,
                    "--repo-root", str(mp["root"])]) == rc
    if err:
        assert err in capsys.readouterr().err


@pytest.mark.parametrize("argv,jobs", [([], lb.DEFAULT_JOBS), (["--jobs", "1"], 1),
                                       (["--jobs", "5"], 5)])
def test_cli_passes_jobs_to_merge_push(mp, monkeypatch, capsys, argv, jobs):
    seen = {}

    def fake(root, branches, **kw):
        seen.update(kw)
        return {"ok": False, "push_line": None, "dry_run": True, "built": [], "held": [],
                "refusals": ["x"], "backfill": {"cross": 0, "audit": 0, "written": False},
                "chain_tip": None, "not_ready": []}
    monkeypatch.setattr(lb, "merge_push", fake)
    lb.main(["one", "--merge-push", "--dry-run", "--suite", *argv, "--json",
             "--repo-root", str(mp["root"])])
    assert seen["jobs"] == jobs


# ---- the push line's main step, run for real (org note 3): one line, bash and zsh

def _ff_repo(tmp_path):
    root = tmp_path / "ff"
    root.mkdir(parents=True)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "T")
    (root / "a").write_text("1\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "a")
    old = sh(root, "rev-parse", "HEAD")
    (root / "a").write_text("2\n")
    sh(root, "commit", "-qam", "b")
    tip = sh(root, "rev-parse", "HEAD")
    sh(root, "reset", "-q", "--hard", old)       # main at old; tip is a fast-forward of it
    return root, old, tip


SHELLS = [s for s in ("zsh", "bash") if shutil.which(s)]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("state", ["on-main", "other-branch", "detached"])
def test_ff_main_command_moves_main_only(tmp_path, shell, state):
    root, old, tip = _ff_repo(tmp_path / state)
    if state == "other-branch":
        sh(root, "checkout", "-q", "-b", "work")
    elif state == "detached":
        sh(root, "checkout", "-q", "--detach")
    head_before = sh(root, "rev-parse", "HEAD")
    line = lb.ff_main_command(root, tip)
    assert line.startswith("! ") and "\n" not in line
    p = subprocess.run([shell, "-c", line.removeprefix("! ")], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert sh(root, "rev-parse", "refs/heads/main") == tip
    if state == "on-main":
        assert sh(root, "rev-parse", "HEAD") == tip
        assert sh(root, "status", "--porcelain") == ""          # the work tree moved too
    else:
        assert sh(root, "rev-parse", "HEAD") == head_before     # nothing else moved
    if state == "other-branch":
        assert sh(root, "rev-parse", "refs/heads/work") == old


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("state", ["on-main", "other-branch"])
def test_ff_main_command_refuses_a_non_fast_forward(tmp_path, shell, state):
    root, old, tip = _ff_repo(tmp_path / state)
    (root / "c").write_text("x\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "diverge")
    diverged = sh(root, "rev-parse", "HEAD")
    if state == "other-branch":
        sh(root, "checkout", "-q", "-b", "work")
    p = subprocess.run([shell, "-c", lb.ff_main_command(root, tip).removeprefix("! ")],
                       capture_output=True, text=True)
    assert p.returncode != 0
    assert sh(root, "rev-parse", "refs/heads/main") == diverged


def test_push_line_runs_as_one_line_in_zsh_after_the_bang(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"])
    assert rep["ok"]
    ff = lb.ff_main_command(mp["root"], rep["chain_tip"])
    assert rep["commands"][1] == ff
    assert f" && {ff.removeprefix('! ')} && " in rep["push_line"]
    if shutil.which("zsh"):          # parses as one zsh line (no execution)
        p = subprocess.run(["zsh", "-n", "-c", rep["push_line"].removeprefix("! ")],
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr



# ---- overnight-brief rule 10: its one command parses and writes the push line (org, 18:3x)

def _rule10_command() -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
    rule = next(ln for ln in text.splitlines() if ln.startswith("10. "))
    cmds = re.findall(r"`([^`]*land_branch\.py --merge-push --dry-run[^`]*)`", rule)
    assert len(cmds) == 1, cmds
    return cmds[0]


def test_rule10_names_the_push_line_file_and_suite():
    argv = shlex.split(_rule10_command())
    assert argv[:3] == ["PYTHONIOENCODING=utf-8", "python3", "tools/land_branch.py"]
    assert {"--merge-push", "--dry-run", "--suite", "--json"} <= set(argv)
    assert argv[argv.index("--push-line-file") + 1] == "output/overnight-$(cat -- <file:mmddyy>)/push-line.txt"


def test_rule10_command_parses_and_writes_the_push_line(mp, monkeypatch, tmp_path, capsys):
    # The template keeps --jobs in prose (org -23); the test adds it to exercise the flag.
    cmd = (_rule10_command().replace('"$(cat -- <file:mmddyy>)"', "120626")
           .replace('"$(cat -- <file:b_one>)" "$(cat -- <file:b_two>)"', "one two"))
    argv = [*shlex.split(cmd)[3:], "--jobs", "2"]
    seen = {}

    def fake(root, branches, **kw):
        seen.update(kw, branches=branches)
        return {"ok": True, "push_line": "! the line", "dry_run": True, "built": [],
                "held": [], "refusals": [], "backfill": {"cross": 0, "audit": 0,
                                                         "written": False},
                "chain_tip": None, "not_ready": []}
    monkeypatch.setattr(lb, "merge_push", fake)
    monkeypatch.chdir(tmp_path)
    assert lb.main([*argv, "--repo-root", str(mp["root"])]) == 0
    assert seen == {"dry_run": True, "want_suite": True, "jobs": 2, "branches": ["one", "two"]}
    assert (tmp_path / "output" / "overnight-120626" / "push-line.txt").read_text() == \
        "! the line\n"


# ---- Grok r2 P0 (land_branch.py:1494): a branch whose merge with main conflicts only in the
# mutation allowlist is accepted by check() (allowlist_ok) and resolved by mc.build. Its
# per-branch suite must run on that resolved tree, not on suite_record's unresolved merge.

MERGING_SUITE_STUB = r'''import json, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, os.environ["LB_REAL_TOOLS"])
import suite_record as sr                       # the real merge: a conflict is a Conflict
a = sys.argv[1:]
if a == ["run", "--help"]:
    print("options:\n  --wait WAIT"); sys.exit(0)
passed = Path(os.environ["LB_PASS_FILE"])
def sha(ref):
    return subprocess.run(["git", "rev-parse", ref + "^{commit}"], capture_output=True,
                          text=True, check=True).stdout.strip()
def tree(base, tip):
    return sr.merged_tree(Path.cwd(), sha(base), sha(tip))
if a[0] == "status":
    sys.exit(0)
base = a[a.index("--base") + 1]
tip = a[a.index("--tip") + 1] if a[0] == "check" else a[a.index("--branch") + 1]
try:
    t = tree(base, tip)
except sr.Conflict:
    print(json.dumps({"status": "ok", "recorded": False, "code": "merge_conflict"})); sys.exit(1)
if a[0] == "check":
    sys.exit(0 if passed.exists() and t in passed.read_text().split() else 1)
with passed.open("a") as f:
    f.write(t + "\n")
print(json.dumps({"status": "ok", "recorded": True})); sys.exit(0)
'''


def test_mp_allowlist_only_conflict_with_main_still_lands(mp, monkeypatch):
    import merge_chain as mc
    (mp["root"] / "tools" / "suite_record.py").write_text(MERGING_SUITE_STUB)
    sh(mp["root"], "commit", "-qam", "checkers: merging stub")
    sh(mp["root"], "update-ref", "refs/remotes/origin/main", sh(mp["root"], "rev-parse", "HEAD"))
    mp["base"] = old_base = sh(mp["root"], "rev-parse", "HEAD")
    monkeypatch.setenv("LB_REAL_TOOLS", str(Path(lb.__file__).resolve().parent))
    monkeypatch.setenv("LB_PASS_FILE", str(mp["tmp"] / "passed-trees.txt"))
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    monkeypatch.setattr(lb, "capacity_reading",
                        lambda: {"slots": 2, "mem_free_pct": 60, "load1": 1.0})
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)
    a = mc.ALLOWLIST
    _, tip = ready_branch(mp, "one", {a: '{\n  "k::one": "r1"\n}\n'})
    root = mp["root"]
    sh(root, "checkout", "-q", "main")
    (root / a).write_text('{\n  "k::main": "rm"\n}\n')
    sh(root, "add", a)
    sh(root, "commit", "-qm", "main allowlist")
    new_main = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", new_main)
    mp["base"] = new_main
    from test_land_branch import gh_main_at
    rep = run_mp(mp, ["one"], gh=gh_main_at(new_main, [old_base],
                                            sh(root, "rev-parse", f"{new_main}^{{tree}}")))
    assert rep["branch_suites"]["one"]["hold"] is None, rep["branch_suites"]
    assert [b["branch"] for b in rep["built"]] == ["one"] and rep["ok"], rep
    assert json.loads(sh(root, "show", f"{rep['chain_tip']}:{a}")) == \
        {"k::main": "rm", "k::one": "r1"}


def test_missing_suite_record_is_never_skipped(bs, monkeypatch):
    """Codex r2 F1: with no suite_record.py, suite_check returns ok with rc None, which
    measured nothing; 'skipped' means a PASS row exists, so such a branch is held."""
    todo = _todo(bs, ["a"], monkeypatch)
    gone = bs["tmp"] / "no-tools"
    gone.mkdir()
    res = _bounded(lambda: lb.start_branch_suites(
        bs["tmp"], gone / "suite_record.py", "b" * 40, todo, 3,
        reading={"slots": 2, "mem_free_pct": 60, "load1": 1.0}))
    assert res["a"]["state"] != "skipped" and res["a"]["hold"], res


@pytest.mark.parametrize("s,want", [
    ({"ok": True, "rc": 0}, True),
    ({"ok": True, "rc": None}, False),       # tool missing: check mode's skip
    ({"ok": False, "rc": 1}, False),
])
def test_has_pass_row_table(s, want):
    assert lb.has_pass_row(s) is want


# suite_target: one row per outcome of the merge check and of mc.build (mutation on 2ac7f320
# left line 211, the ChainError fallback, unkilled).
@pytest.mark.parametrize("merge,build,want", [
    ({"clean": True, "files": []}, "merge", "tip"),
    ({"clean": False, "error": "bad ref", "files": []}, "merge", "tip"),
    ({"clean": False, "files": ["a.py"]}, "merge", "tip"),
    ({"clean": False, "files": ["a.py", "tools/mutation-allow.json"]}, "merge", "tip"),
    ({"clean": False, "files": ["tools/mutation-allow.json"]}, "merge", "merge"),
    ({"clean": False, "files": ["tools/mutation-allow.json"]}, "chain_error", "tip"),
    ({"clean": False, "files": ["tools/mutation-allow.json"]}, "git_error", "tip"),
])
def test_suite_target_table(monkeypatch, tmp_path, merge, build, want):
    import merge_chain as mc
    assert mc.ALLOWLIST == "tools/mutation-allow.json"
    monkeypatch.setattr(lb, "merge_check", lambda root, a, b: dict(merge))

    def fake_build(root, p1, p2, message):
        if build == "chain_error":
            raise mc.ChainError("no merge")
        if build == "git_error":
            raise mc.GitError("git failed")
        return "merge"
    monkeypatch.setattr(lb.mc, "build", fake_build)
    assert lb.suite_target(tmp_path, "base", "tip", "one") == want
