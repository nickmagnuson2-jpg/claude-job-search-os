"""S14 (swarm 121326, 2026-12-15): the live-data preflight lets another session's log writers
append while it runs, and a --suite dry run starts the suite of a branch held only for a
missing PASS row. Brief: output/swarm-121326/brief.md section S14, Target (a) and (b)."""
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
    PASS_ROW_HOOK, _pf_commit, mp, pf_main, ready_branch, repo, run_mp, seed_branch_ledgers, sh,
)

WS = "data/workstreams/a.md"
FL = "memory/friction-log.md"


def _env(**extra):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", **extra}
    env.pop("PYTEST_ADDOPTS", None)
    return env


def ws_append(path: Path, title: str = "X: y", body: str = "line\n"):
    """The real writer: workstream_write add-section, as another session runs it."""
    p = subprocess.run([sys.executable, str(TOOLS_DIR / "workstream_write.py"), "add-section",
                        str(path), "--title", title, "--body-file", "-"],
                       input=body, capture_output=True, text=True, env=_env())
    assert p.returncode == 0, p.stdout + p.stderr


def fl_append(ledger: Path, surface: str, nature: str):
    """The real writer: friction_log append (a new row, or a bump of the matching one)."""
    p = subprocess.run([sys.executable, str(TOOLS_DIR / "friction_log.py"), "append",
                        surface, nature], capture_output=True, text=True,
                       env=_env(FRICTION_LEDGER=str(ledger)))
    assert p.returncode == 0 and '"status": "ok"' in p.stdout, p.stdout + p.stderr


@pytest.fixture
def logs(tmp_path):
    """A main checkout's two watched logs, each written once by its real writer."""
    m = tmp_path / "m"
    (m / "data" / "workstreams").mkdir(parents=True)
    (m / WS).write_text("STATUS: active\n")
    ws_append(m / WS, "S0: first")
    fl_append(m / FL, "tool_a.py", "placeholder failure one")
    fl_append(m / FL, "tool_c.py", "another placeholder thing")
    return m


def _judge(m: Path, act) -> list[str]:
    """snapshot, the writer or edit, snapshot: what the preflight would refuse."""
    before, saved = lb.data_snapshot(m), lb.watched_bytes(m)
    act(m)
    return lb.snapshot_changes(before, lb.data_snapshot(m), m, saved)


def _swap_rows(text: str, a: str, b: str) -> str:
    """The ledger with the two table rows naming a and b exchanged, every other line kept."""
    lines = text.splitlines(keepends=True)
    i = next(n for n, ln in enumerate(lines) if ln.startswith("|") and a in ln)
    j = next(n for n, ln in enumerate(lines) if ln.startswith("|") and b in ln)
    lines[i], lines[j] = lines[j], lines[i]
    return "".join(lines)


def _rewrite(rel, fn):
    def act(m):
        p = m / rel
        p.write_text(fn(p.read_text()))
    return act


# ---- (a) one row per spelling: what the preflight lets through and what it still refuses
PASSES = [
    ("workstream add-section", lambda m: ws_append(m / WS, "S9: other session")),
    ("two add-sections", lambda m: (ws_append(m / WS, "S9: a"), ws_append(m / WS, "S9: b"))),
    ("friction new row", lambda m: fl_append(m / FL, "tool_z.py", "a new placeholder error")),
    ("friction bump", lambda m: fl_append(m / FL, "tool_a.py", "placeholder failure one")),
    ("friction bump twice", lambda m: (fl_append(m / FL, "tool_a.py", "placeholder failure one"),
                                       fl_append(m / FL, "tool_a.py", "placeholder failure one"))),
    ("friction bump and new row", lambda m: (
        fl_append(m / FL, "tool_c.py", "another placeholder thing"),
        fl_append(m / FL, "tool_q.py", "yet another placeholder"))),
    ("nothing changed", lambda m: None),
]

REFUSES = [
    ("workstream rewrite of old text", WS,
     _rewrite(WS, lambda t: t.replace("S0: first", "S0: changed"))),
    ("workstream shrink", WS, _rewrite(WS, lambda t: t[:-5])),
    ("workstream prepend", WS, _rewrite(WS, lambda t: "new top\n" + t)),
    ("workstream deleted", WS, lambda m: (m / WS).unlink()),
    ("new workstream file", "data/workstreams/new.md",
     lambda m: (m / "data/workstreams/new.md").write_text("x\n")),
    ("workstream in a subfolder", "data/workstreams/archive/old.md",
     lambda m: ((m / "data/workstreams/archive").mkdir(),
                (m / "data/workstreams/archive/old.md").write_text("x\n"))),
    ("tracked data file edit", "data/notes.md",
     lambda m: (m / "data/notes.md").write_text("edited\n")),
    ("other memory file", "memory/lessons.md",
     lambda m: (m / "memory/lessons.md").write_text("x\n")),
    ("friction old row changed", FL,
     _rewrite(FL, lambda t: t.replace("another placeholder thing", "another edited thing"))),
    ("friction old row dropped", FL,
     _rewrite(FL, lambda t: "\n".join(ln for ln in t.splitlines()
                                       if "tool_c.py" not in ln) + "\n")),
    ("friction count lowered", FL,
     lambda m: (fl_append(m / FL, "tool_a.py", "placeholder failure one"),)),   # set below
    ("friction preamble edited", FL, _rewrite(FL, lambda t: t.replace("# Friction Log", "# Log"))),
    ("friction trailing text added", FL, _rewrite(FL, lambda t: t + "\nnotes after\n")),
    ("friction new row with count 3", FL, _rewrite(FL, lambda t: t.replace(
        "|---|---|---|---|---|---|---|\n",
        "|---|---|---|---|---|---|---|\n| 2026-12-15 | t.py | new thing | x | 3 | x | friction |\n"))),
    ("friction marker removed", FL, _rewrite(FL, lambda t: t.replace("## Entries", "## E"))),
    # Codex r1 F3: the writer keeps the old rows' order; only a bumped row moves to the top.
    ("friction two old rows swapped", FL, _rewrite(FL, lambda t: _swap_rows(t, "tool_a.py", "tool_c.py"))),
    # Grok r1 F1: bytes read_ledger drops (header, separator, the gap after the marker).
    ("friction header edited", FL, _rewrite(FL, lambda t: t.replace("| Kind |", "| Type |", 1))),
    ("friction separator edited", FL,
     _rewrite(FL, lambda t: t.replace("|---|---|---|---|---|---|---|", "|--|---|---|---|---|---|---|", 1))),
    ("friction gap after marker", FL, _rewrite(FL, lambda t: t.replace("## Entries\n", "## Entries\n\n\n", 1))),
    ("friction log deleted", FL, lambda m: (m / FL).unlink()),
]


@pytest.mark.parametrize("name,act", PASSES, ids=[p[0] for p in PASSES])
def test_a_writer_shaped_change_to_a_watched_log_does_not_refuse(logs, name, act):
    assert _judge(logs, act) == []


@pytest.mark.parametrize("name,rel,act", REFUSES, ids=[r[0] for r in REFUSES])
def test_any_other_change_still_refuses(logs, name, rel, act):
    (logs / "data" / "notes.md").write_text("ok\n")
    (logs / "memory" / "lessons.md").write_text("ok\n")
    if name == "friction count lowered":
        fl_append(logs / FL, "tool_a.py", "placeholder failure one")     # count 2 before
        act = _rewrite(FL, lambda t: t.replace("| 2 |", "| 1 |"))
    assert rel in _judge(logs, act)


def test_a_bump_on_another_surface_and_nature_is_not_a_bump():
    import friction_log as fl
    old = fl.parse_row("| 2026-12-15 | a.py | n one | x | 1 | x | friction |")
    assert lb._bumps(fl.parse_row("| 2026-12-15 | a.py | n one | x | 2 | x | friction |"), old)
    assert not lb._bumps(fl.parse_row("| 2026-12-15 | b.py | n one | x | 2 | x | friction |"), old)
    assert not lb._bumps(fl.parse_row("| 2026-12-15 | a.py | n two | x | 2 | x | friction |"), old)
    assert not lb._bumps(fl.parse_row("| 2026-12-15 | a.py | n one | x | 1 | x | friction |"), old)
    assert not lb._bumps({}, old)


@pytest.mark.parametrize("rel,watched", [
    ("data/workstreams/a.md", True), ("memory/friction-log.md", True),
    ("data/workstreams/a.json", False), ("data/workstreams/x/a.md", False),
    ("data/notes.md", False), ("memory/lessons.md", False), ("data/workstreamsx/a.md", False),
    ("memory/friction-log.md.bak", False),
])
def test_watched_log_names_only_the_two_writers_files(rel, watched):
    assert lb.watched_log(rel) is watched


@pytest.mark.parametrize("rel,old,new,ok", [
    (WS, b"a\n", b"a\nb\n", True), (WS, b"a\n", b"a\n", True), (WS, b"a\n", b"b\n", False),
    (WS, None, b"a\n", False), (WS, b"a\n", None, False),
    ("data/notes.md", b"a\n", b"a\nb\n", False),          # an append to an unwatched file
    (FL, b"x", b"x", True), (FL, b"no marker", b"no marker more", False),
])
def test_allowed_change_table(rel, old, new, ok):
    assert lb.allowed_change(rel, old, new) is ok


def test_two_arg_snapshot_changes_is_unchanged():
    a = {"x": (1, 1)}
    assert lb.snapshot_changes(a, {"x": (2, 1)}) == ["x"]


def test_the_friction_parse_is_imported_not_copied():
    src = Path(lb.__file__).read_text()
    assert "def read_ledger" not in src and "def parse_row" not in src
    assert "fl.read_ledger()" in src and "fl.parse_row(" in src


def test_friction_parse_leaves_the_module_ledger_as_it_was(logs):
    import friction_log as fl
    saved = fl.LEDGER
    lb._friction_ledger((logs / FL).read_bytes())
    lb._friction_ledger(b"broken")
    assert fl.LEDGER == saved


# ---- (a) through the real preflight: another process appends during the run
@pytest.mark.parametrize("writer,ok", [("workstream", True), ("friction", True),
                                       ("rewrite", False)])
def test_preflight_lets_a_concurrent_log_append_through(pf_main, writer, ok):
    fl_append(pf_main / FL, "tool_a.py", "placeholder failure one")
    tw = str(TOOLS_DIR / "workstream_write.py")
    fw = str(TOOLS_DIR / "friction_log.py")
    act = {
        "workstream": f"subprocess.run([sys.executable, {tw!r}, 'add-section', "
                      f"'data/workstreams/a.md', '--title', 'S9: x', '--body-file', '-'], "
                      "input='b\\n', text=True, check=True)",
        "friction": f"subprocess.run([sys.executable, {fw!r}, 'append', 'tool_a.py', "
                    "'placeholder failure one'], check=True, "
                    f"env={{**os.environ, 'FRICTION_LEDGER': {FL!r}}})",
        "rewrite": "pathlib.Path('data/workstreams/a.md').write_text('STATUS: active, edited\\n')",
    }[writer]
    (pf_main / "tests" / "test_other_session.py").write_text(
        "import os, pathlib, subprocess, sys, pytest\n\n\n@pytest.mark.live_data\n"
        f"def test_other_session_writes():\n    {act}\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main)
    if ok:
        assert pf["ok"], pf
    else:
        assert not pf["ok"] and pf["data_changed"] == [WS]


# ---- (b) a branch held only for no PASS row gets its suite started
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
    assert code.count("def allowed_change(") == 1 and code.count("def watched_log(") == 1
