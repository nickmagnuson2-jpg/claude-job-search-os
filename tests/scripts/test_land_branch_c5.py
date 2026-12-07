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

BRANCH_SUITE_STUB = r'''import json, os, sys, time
a = sys.argv[1:]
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
if b in os.environ.get("LB_FAIL", "").split(","):
    print(json.dumps({"status": "error", "code": "tests_failed"})); sys.exit(1)
if b not in os.environ.get("LB_NO_ROW", "").split(","):
    open(passed, "a").write(b + "\n")
print(json.dumps({"status": "ok", "recorded": True})); sys.exit(0)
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
    for k in ("LB_HELD", "LB_FAIL", "LB_NO_ROW", "LB_GRANTS_FILE", "LB_SLEEP"):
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


def _run_bs(bs, todo, slots=2, jobs=3, **kw):
    return lb.start_branch_suites(bs["tmp"], bs["tools"] / "suite_record.py", "b" * 40, todo,
                                  jobs, reading={"slots": slots, "mem_free_pct": 60,
                                                 "load1": 1.0}, **kw)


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
    real_sleep = time_sleep = lb.time.sleep
    calls = []

    def interrupt(s):
        calls.append(s)
        if len(calls) == 11:          # one interrupt, as Ctrl-C sends
            raise KeyboardInterrupt
        real_sleep(0.05)
    monkeypatch.setattr(lb.time, "sleep", interrupt)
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
    del time_sleep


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


@pytest.mark.parametrize("argv,rc", [(["--jobs", "0"], 2), (["--jobs", "-1"], 2),
                                     (["--jobs", "x"], 2)])
def test_cli_jobs_must_be_a_positive_int(mp, capsys, argv, rc):
    assert lb.main(["one", "--merge-push", "--dry-run", "--suite", *argv,
                    "--repo-root", str(mp["root"])]) == rc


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
    assert argv[argv.index("--push-line-file") + 1] == "output/overnight-<MMDDYY>/push-line.txt"


def test_rule10_command_parses_and_writes_the_push_line(mp, monkeypatch, tmp_path, capsys):
    cmd = (_rule10_command().replace("[--jobs N]", "--jobs 2").replace("<MMDDYY>", "120626")
           .replace("<b1> <b2> ...", "one two"))
    argv = shlex.split(cmd)[3:]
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
