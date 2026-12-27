"""One suite per push (Nick, 2026-12-26 08:55): branches that lack only a suite PASS row are joined,
one suite runs on the joined tip, and check mode finds that run's row for the same branches."""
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
    PASS_ROW_HOOK, gh_local_main, mp, ready_branch, repo, run_mp, seed_branch_ledgers, sh,
)


# ---- which refusals leave a branch in the joined run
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
if os.environ.get("LB_SUITE_FAIL"):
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


def _runs():
    """The --branch value of every suite run started so far."""
    log = Path(os.environ["LB_ARGV_LOG"])
    rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    return [a[a.index("--branch") + 1] for a in rows if a[:2] == ["suite", "run"]]


def _check(mp, names):
    """Check mode as the CLI runs it."""
    rep = lb.check(mp["root"], names, gh=gh_local_main(mp), descriptions=True)
    return rep, {r["branch"]: r for r in rep["branches"]}


@pytest.mark.parametrize("dry_run", [True, False])
def test_branches_without_a_row_are_joined_and_one_suite_runs(mp, monkeypatch, dry_run):
    _row_gate(mp, monkeypatch)
    names = ["w", "x", "y", "z"]
    tips = _branches(mp, names)
    pre, _ = _check(mp, names)
    assert all(lb.suite_only_hold(r["refusals"]) for r in pre["branches"]), pre["branches"]
    rep = run_mp(mp, names, dry_run=dry_run, checkers=mp["root"] / "tools")
    assert rep["ok"], rep["refusals"]
    assert [(b["branch"], b["tip"]) for b in rep["built"]] == list(tips.items())
    assert rep["held"] == [] and rep["push_line"]
    assert _runs() == [rep["chain_tip"]]


def test_a_red_joined_run_gives_no_push_line_and_names_the_steps(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one", "two"])
    monkeypatch.setenv("LB_SUITE_FAIL", "1")
    rep = run_mp(mp, ["one", "two"])
    assert not rep["ok"] and rep["push_line"] is None and rep["commands"] == []
    assert _runs() == [rep["chain_tip"]]
    assert "'Red joined run' in docs/tools-reference.md" in rep["refusals"][0]
    docs = Path(lb.__file__).resolve().parents[1] / "docs" / "tools-reference.md"
    assert "**Red joined run" in docs.read_text(encoding="utf-8")
    after, by = _check(mp, ["one", "two"])
    assert not after["all_ready"] and not by["one"]["ready"]


def test_without_suite_the_tip_is_built_but_nothing_may_be_pushed(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one"])
    rep = run_mp(mp, ["one"], want_suite=False)
    assert [b["branch"] for b in rep["built"]] == ["one"]
    assert not rep["ok"] and rep["push_line"] is None and _runs() == []


# One row per kind of refusal besides the missing PASS row: none may enter the joined tip, in
# either mode, and the other branch is joined without it.
def _dirty(mp, wt, mpatch):
    (wt / "bad.py").write_text("x = 2\n")


def _no_description(mp, wt, mpatch):
    (mp["root"] / "output" / "landing-descriptions" / "bad.md").unlink()


def _upstream_main(mp, wt, mpatch):
    sh(wt, "config", "branch.bad.remote", "origin")
    sh(wt, "config", "branch.bad.merge", "refs/heads/main")


def _step_refuses(step, result):
    def breaks(mp, wt, mpatch):
        real = getattr(lb, step)
        mpatch.setattr(lb, step, lambda tools, w, *a, **k:
                       dict(result) if Path(w) == Path(wt) else real(tools, w, *a, **k))
    return breaks


def _review_gate(mp, wt, mpatch):
    real = lb.base_gate
    mpatch.setattr(lb, "base_gate", lambda root, w, *a: {
        "rc": 1, "ok": False, "reason": "BLOCKED: cross-model gate refused", "merge": None}
        if Path(w) == Path(wt) else real(root, w, *a))


HELD_FOR = [
    ("uncommitted change", _dirty),
    ("no description", _no_description),
    ("upstream is main", _upstream_main),
    ("no review", _review_gate),
    ("no privacy audit", _step_refuses("audit_check", {"rc": 1, "ok": False})),
    ("private name", _step_refuses("pii_scan", {"rc": 2, "ok": True, "hits": ["bad.py: x"],
                                                "ambiguous": []})),
    ("no mutation record", _step_refuses("mutation_record_check",
                                         {"problems": ["no mutation record"], "notes": []})),
    ("review rounds", _step_refuses("review_round_check", {"ok": False, "problem": "4 rounds"})),
]


@pytest.mark.parametrize("breaks", [b for _, b in HELD_FOR], ids=[i for i, _ in HELD_FOR])
def test_a_branch_held_for_another_reason_is_never_joined(mp, monkeypatch, breaks):
    _row_gate(mp, monkeypatch)
    wt, tip = ready_branch(mp, "bad", {"bad.py": "x = 1\n"})
    seed_branch_ledgers(wt, tip)
    _branches(mp, ["good"])
    breaks(mp, wt, monkeypatch)
    before, by = _check(mp, ["bad", "good"])
    assert before["joined"]["branches"] == ["good"] and not by["bad"]["ready"]
    rep = run_mp(mp, ["bad", "good"])
    assert [b["branch"] for b in rep["built"]] == ["good"], rep["held"]
    assert _held(rep)["bad"] and not lb.suite_only_hold(_held(rep)["bad"])
    assert subprocess.run(["git", "-C", str(mp["root"]), "merge-base", "--is-ancestor", tip,
                           rep["chain_tip"]]).returncode == 1


def test_check_mode_is_ready_after_the_joined_run_and_starts_no_suite(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one", "two"])
    before, by = _check(mp, ["one", "two"])
    assert not before["all_ready"] and before["joined"]["ok"] is False
    assert "waits only for a suite PASS row of the joined tree of: one, two" in by["one"]["notes"]
    assert _runs() == []
    rep = run_mp(mp, ["one", "two"])
    assert rep["ok"]
    after, by = _check(mp, ["one", "two"])
    assert after["all_ready"] and after["joined"]["ok"] is True
    assert "the suite PASS row of the joined tree of: one, two covers it; land it with " \
        "--merge-push" in by["two"]["notes"]
    assert by["one"]["refusals"] == [] and by["two"]["refusals"] == []
    assert after["push_commands"] == []          # the hook would refuse each branch's own push
    assert "ALL READY" in lb.render(after).splitlines()
    alone, _ = _check(mp, ["one"])               # its own merged tree has no row
    assert not alone["all_ready"]
    assert _runs() == [rep["chain_tip"]]


def _move_tip(mp):
    wt = mp["root"].parent / "wt-two"
    wt = wt if wt.exists() else Path(lb.parse_worktrees(
        sh(mp["root"], "worktree", "list", "--porcelain"))["two"])
    (wt / "two.py").write_text("two = 2\n")
    sh(wt, "commit", "-qam", "moved")
    seed_branch_ledgers(wt, sh(wt, "rev-parse", "HEAD"))     # reviewed again: only the row is old


def _move_main(mp):
    root = mp["root"]
    (root / "moved.txt").write_text("x\n")
    sh(root, "add", "moved.txt")
    sh(root, "commit", "-qm", "main moved")
    sh(root, "update-ref", "refs/remotes/origin/main", sh(root, "rev-parse", "HEAD"))
    mp["base"] = sh(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("move", [_move_tip, _move_main])
def test_check_mode_refuses_the_set_once_something_moved(mp, monkeypatch, move):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one", "two"])
    rep = run_mp(mp, ["one", "two"])
    assert rep["ok"] and _check(mp, ["one", "two"])[0]["all_ready"]
    move(mp)
    after, by = _check(mp, ["one", "two"])
    assert not after["all_ready"] and after["joined"]["ok"] is False
    assert lb.suite_only_hold(by["one"]["refusals"]) and lb.suite_only_hold(by["two"]["refusals"])
    assert _runs() == [rep["chain_tip"]]         # still the one run of the landing command


def test_check_mode_names_why_a_waiting_branch_cannot_join(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    for n in ("one", "two"):
        wt, tip = ready_branch(mp, n, {"same.py": f"{n} = 1\n"})
        seed_branch_ledgers(wt, tip)
    _branches(mp, ["free"])
    names = ["one", "two", "free"]               # the conflicting pair is joined last
    rep, by = _check(mp, names)
    assert rep["joined"]["branches"] == ["free", "one"]
    assert not by["two"]["ready"] and len(by["two"]["refusals"]) == 2
    assert "same.py" in by["two"]["refusals"][1]
    run = run_mp(mp, names)
    assert run["chain_tip"] and [b["branch"] for b in run["built"]] == ["free", "one"]
    assert _held(run)["two"][0].endswith("conflicts in same.py")
    after, by = _check(mp, names)       # the row of "one" never covers "two"
    assert after["joined"]["ok"] is True and by["one"]["ready"]
    assert not by["two"]["ready"] and not after["all_ready"]
    assert len(by["two"]["refusals"]) == 2


def test_check_mode_joins_nothing_when_no_branch_waits_for_a_row(mp, monkeypatch):
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one"])
    assert run_mp(mp, ["one"])["ok"]             # one branch: the joined tree is its own
    rep, _ = _check(mp, ["one"])
    assert rep["all_ready"] and rep["joined"] is None


def test_check_mode_needs_a_row_not_a_missing_tool(mp, monkeypatch):
    """suite_check says ok with rc None when suite_record.py is absent: that measured nothing."""
    _row_gate(mp, monkeypatch)
    _branches(mp, ["one"])
    monkeypatch.setattr(lb, "suite_check", lambda *a, **k: {"ok": True, "rc": None})
    rep, by = _check(mp, ["one"])
    assert rep["joined"]["ok"] is False and not by["one"]["ready"]


def test_the_joined_tree_has_one_definition():
    src = Path(lb.__file__).read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
    assert code.count("def suite_only_hold(") == 1
    assert code.count("no suite PASS row for") == 1
    assert code.count("def join_branches(") == 1 and code.count("= join_branches(") == 2
    assert code.count("mc.build(") == 2          # join_branches, and base_gate's one-branch merge
