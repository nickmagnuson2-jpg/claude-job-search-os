"""land_branch --merge-push: the push line's main step, the allowlist conflict, and overnight-brief
rule 10's one command. A file of its own so a mutant on these lines is killed in seconds, not by the 175 s
test_land_branch.py (S1 19:21, org ruling)."""
from __future__ import annotations

import json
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
    mp, ready_branch, repo, run_mp, sh,
)

TEMPLATE = Path(__file__).resolve().parents[2] / "framework" / "templates" / "overnight-brief.md"


# ---------------------------------------------------------------- C5: per-branch suites
# land_branch --merge-push --dry-run --suite runs every branch's missing per-branch suite itself,
# at most min(capacity_probe slots, --jobs) at once, and holds a branch whose merged tree has
# no PASS row before the chain is built (design 120426 C5, swarm 120426c S1).


# ---- each surviving or timed-out mutant of the 2116665f run gets a row here (S1 22:02 handoff)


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


# Killed by test_land_branch.py in the hand check (line 1750, 2507.F1); collected here too so
# the C5-only mutation run sees the kill.
from test_land_branch import test_verify_landed_short_write_says_partly_written  # noqa: E402,F401,E501


def test_no_second_reuse_key_is_built():
    """One definition: suite_record.reuse_key is the only key; land_branch never calls it or
    builds its own."""
    src = (Path(lb.__file__)).read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
    assert not re.search(r"reuse_key\s*\(", code)


# ---- the merge-push integration: a branch whose per-branch suite fails is never chained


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
    cmd = (_rule10_command().replace('"$(cat -- <file:mmddyy>)"', "120626")
           .replace('"$(cat -- <file:b_one>)" "$(cat -- <file:b_two>)"', "one two"))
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
    assert seen == {"dry_run": True, "want_suite": True, "branches": ["one", "two"]}
    assert (tmp_path / "output" / "overnight-120626" / "push-line.txt").read_text() == \
        "! the line\n"


# ---- Grok r2 P0 (land_branch.py:1494): a branch whose merge with main conflicts only in the
# mutation allowlist is accepted by check() (allowlist_ok) and resolved by mc.build. The
# suite must run on that resolved tree, not on suite_record's unresolved merge.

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
    assert [b["branch"] for b in rep["built"]] == ["one"] and rep["ok"], rep
    assert json.loads(sh(root, "show", f"{rep['chain_tip']}:{a}")) == \
        {"k::main": "rm", "k::one": "r1"}


@pytest.mark.parametrize("s,want", [
    ({"ok": True, "rc": 0}, True),
    ({"ok": True, "rc": None}, False),       # tool missing: check mode's skip
    ({"ok": False, "rc": 1}, False),
])
def test_has_pass_row_table(s, want):
    assert lb.has_pass_row(s) is want


