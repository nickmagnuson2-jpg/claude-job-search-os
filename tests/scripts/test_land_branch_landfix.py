"""S14 (swarm 121326, 2026-12-15): a --suite dry run starts the suite of a branch held only for
a missing PASS row. Brief: output/swarm-121326/brief.md section S14, Target (b)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import land_branch as lb  # noqa: E402
from test_land_branch import (  # noqa: E402,F401
    PASS_ROW_HOOK, mp, ready_branch, repo, run_mp, seed_branch_ledgers, sh,
)


# ---- a branch held only for no PASS row gets its suite started
@pytest.mark.parametrize("reasons,only", [
    (["push gate rc 1: BLOCKED: no suite PASS row for abc merged onto def."], True),
    (["push gate rc 1: BLOCKED: no suite PASS row for tree abc"], True),
    (["push gate rc 1: BLOCKED: no suite PASS row for a", "push gate rc 1: BLOCKED: no "
      "suite PASS row for b"], True),
    ([], False),
    (["push gate rc 1: BLOCKED: cross-model gate refused"], False),
    (["push gate rc 1: BLOCKED: no suite PASS row for a", "worktree has uncommitted changes"],
     False),
    (["push gate rc 2: BLOCKED: no suite PASS row for a"], False),
    (["x push gate rc 1: BLOCKED: no suite PASS row for a"], False),
    (["audit_pii_record check rc 1"], False),
])
def test_suite_only_hold_table(reasons, only):
    assert lb.suite_only_hold(reasons) is only


ROW_SUITE_STUB = r'''import json, os, subprocess, sys
a = sys.argv[1:]
if a[:2] == ["run", "--help"]:
    print("options:\n  --wait WAIT"); sys.exit(0)
open(os.environ["LB_ARGV_LOG"], "a").write(json.dumps(["suite", *a]) + "\n")
if a[0] == "status":
    print(json.dumps({"held": []})); sys.exit(0)
def arg(k):
    return a[a.index(k) + 1]
common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                        capture_output=True, text=True).stdout.strip()
ledger = os.path.join(os.path.dirname(common), "tools", ".suite-ledger.jsonl")
tip = arg("--tip") if a[0] == "check" else arg("--branch")
base = arg("--base")
tree = subprocess.run(["git", "merge-tree", "--write-tree", base, tip],
                      capture_output=True, text=True).stdout.split("\n")[0].strip()
if a[0] == "check":
    rows = open(ledger).read() if os.path.exists(ledger) else ""
    sys.exit(0 if tree and tree in rows else 1)
if tip in os.environ.get("LB_SUITE_FAIL", "").split(","):
    print(json.dumps({"status": "error", "code": "tests_failed"})); sys.exit(1)
open(ledger, "a").write(json.dumps({"kind": "suite", "verdict": "pass", "tree": tree}) + "\n")
print(json.dumps({"status": "ok", "recorded": True})); sys.exit(0)
'''


def _row_gate(mp, monkeypatch):
    """mp with the PASS-row push gate and a suite stub that writes and checks merged-tree rows
    (never MP_HOOK, which emits no missing-row refusal)."""
    root = mp["root"]
    (root / "tools" / "hooks" / "pre-push").write_text(PASS_ROW_HOOK)
    (root / "tools" / "suite_record.py").write_text(ROW_SUITE_STUB)
    sh(root, "commit", "-qam", "checkers: PASS-row gate and row-writing suite stub")
    sh(root, "update-ref", "refs/remotes/origin/main", sh(root, "rev-parse", "HEAD"))
    mp["base"] = sh(root, "rev-parse", "HEAD")
    installed = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path",
                        "hooks")) / "pre-push"
    installed.write_text(PASS_ROW_HOOK)
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    monkeypatch.setattr(lb, "capacity_reading",
                        lambda: {"slots": 4, "mem_free_pct": 60, "load1": 1.0})
    monkeypatch.delenv("LB_SUITE_FAIL", raising=False)
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)


def _branches(mp, names):
    tips = {}
    for n in names:
        wt, tip = ready_branch(mp, n, {f"{n}.py": f"{n} = 1\n"})
        seed_branch_ledgers(wt, tip)
        tips[n] = tip
    return tips


def _held(rep):
    return {h["branch"]: h["reasons"] for h in rep["held"]}


def test_branches_held_only_for_no_pass_row_get_their_suites_and_land(mp, monkeypatch):
    """The 121426 09:14 shape: 4 branches, none with a PASS row. On main they were all held
    and no suite started; now each suite runs and all 4 chain."""
    _row_gate(mp, monkeypatch)
    names = ["w", "x", "y", "z"]
    _branches(mp, names)
    pre = lb.check(mp["root"], names, gh=run_mp.__globals__["gh_local_main"](mp))
    assert all(lb.suite_only_hold(r["refusals"]) for r in pre["branches"]), pre["branches"]
    rep = run_mp(mp, names)
    assert rep["ok"], rep["refusals"]
    assert sorted(b["branch"] for b in rep["built"]) == names
    assert {b: s["state"] for b, s in rep["branch_suites"].items()} == \
        {n: "started" for n in names}
    assert rep["held"] == [] and rep["push_line"]


def test_a_branch_whose_started_suite_fails_is_still_held(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    tips = _branches(mp, ["one", "two"])
    monkeypatch.setenv("LB_SUITE_FAIL", "one")
    rep = run_mp(mp, ["one", "two"])
    assert [b["branch"] for b in rep["built"]] == ["two"]
    assert "has no PASS row" in _held(rep)["one"][0]
    assert tips["one"] not in (rep["push_line"] or "")


def test_without_suite_a_no_pass_row_branch_stays_held(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one"])
    rep = run_mp(mp, ["one"], want_suite=False)
    assert rep["branch_suites"] == {}
    assert lb.suite_only_hold(_held(rep)["one"])


def test_a_real_run_never_turns_a_no_pass_row_hold_into_a_candidate(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one"])
    rep = run_mp(mp, ["one"], dry_run=False, want_suite=True, checkers=mp["root"] / "tools")
    assert rep["branch_suites"] == {} and rep["built"] == []
    assert lb.suite_only_hold(_held(rep).get("one", [])) or rep["refusals"]


def test_a_branch_with_another_refusal_too_is_not_a_candidate(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    wt, _ = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    (wt / "one.py").write_text("x = 2\n")             # uncommitted: a second refusal
    rep = run_mp(mp, ["one"])
    assert rep["branch_suites"] == {}
    reasons = _held(rep)["one"]
    assert any("uncommitted" in r for r in reasons) and not lb.suite_only_hold(reasons)


def test_one_definition_of_the_candidate_rule():
    src = Path(lb.__file__).read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
    assert code.count("def suite_only_hold(") == 1
    assert code.count("no suite PASS row for") == 1
