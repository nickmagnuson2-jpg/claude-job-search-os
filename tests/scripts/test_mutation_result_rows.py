"""Each finished mutation run that tried a break leaves one row (swarm 122726 S10, design C part 1).

What a first run missed was kept nowhere: the records saved for landing are written after the
tests were repaired. mutation_check.py adds the row where it prints its result.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import mutation_check as mc  # noqa: E402
import mutation_self as ms  # noqa: E402
import vault_paths  # noqa: E402

ROWS = Path("output") / "analysis" / "mutation-runs" / "results.jsonl"
TARGET, TEST = "tools/sample_tool.py", "tests/scripts/test_sample_tool.py"
# No test looks at `seen`, so the mutant of its line survives; every other one is killed.
BEFORE = "def g(x):\n    return not x\n"
SOURCE = BEFORE + "\n\ndef f(x):\n    seen = x > 1\n    return x\n"
CHECKS = ("import sample_tool\n\n\ndef test_g():\n    assert sample_tool.g(0) is True\n\n\n"
          "def test_f():\n    assert sample_tool.f(5) == 5\n")


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=str(cwd), env=env, capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def side(tmp_path):
    """A linked worktree on branch `side` of a repo that holds the real tools."""
    repo = tmp_path / "main"
    (repo / "tests" / "scripts").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "tools", repo / "tools",
                    ignore=lambda d, names: [n for n in names if not n.endswith(".py")])
    (repo / "tests" / "conftest.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))\n",
        encoding="utf-8")
    (repo / ".gitignore").write_text("/output/\n__pycache__/\n", encoding="utf-8")
    (repo / TARGET).write_text(BEFORE, encoding="utf-8")
    (repo / TEST).write_text(CHECKS, encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    (wt / TARGET).write_text(SOURCE, encoding="utf-8")
    _git(wt, "commit", "-qam", "change")
    return wt


def _env(**extra):
    """No MUTATION_* of an outer run, and none of the throwaway row file of tests/conftest.py:
    these runs write where a real one does, in the main checkout of their own repo."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MUTATION_", "GIT_")) and k != "CLAUDECODE"}
    return {**env, "PYTHONIOENCODING": "utf-8", **extra}


def _check(wt, *args, **extra):
    r = subprocess.run([sys.executable, str(wt / "tools" / "mutation_check.py"), TARGET,
                        "--base", "main", "--tests", TEST, "--timeout", "60", *args],
                       cwd=str(wt), env=_env(**extra), capture_output=True, text=True)
    return r, json.loads(r.stdout)


def _rows(wt):
    path = Path(vault_paths.main_checkout(wt)) / ROWS
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("flags, scope, tried", [
    ([], "diff", 2),
    (["--changed-lines-only"], "changed_lines_only", 2),
    (["--whole-file"], "whole_file", 3),
    (["--in-worktree"], "diff", 2),
    (["--in-worktree", "--changed-lines-only"], "changed_lines_only", 2),
], ids=lambda v: " ".join(v) or "default" if isinstance(v, list) else None)
def test_a_finished_run_leaves_one_row_with_its_branch_and_what_it_missed(side, flags, scope, tried):
    r, d = _check(side, *flags)
    assert r.returncode == 2 and d["status"] == "survivors", r.stdout + r.stderr
    (row,) = _rows(side)
    (gap,) = d["survivors"]
    assert row.pop("started_at") <= row.pop("ended_at")
    assert row == {
        "branch": "side", "commit": _git(side, "rev-parse", "HEAD"), "target": TARGET,
        "scope": scope, "status": "survivors", "tried": tried, "missed": 1,
        "missed_list": [{"key": gap["key"], "line": 6}],
        "allowlisted": 0, "timed_out": 0, "unfinished": 0}


def test_a_run_of_the_sweep_leaves_a_row_with_the_checked_out_branch(side):
    _check(side, MUTATION_SWEEP_ACTIVE="1")
    (row,) = _rows(side)
    assert row["branch"] == "side"


def test_mutation_self_passes_the_branch_its_detached_trees_cannot_name(side, tmp_path, monkeypatch):
    seen = {}

    def engine(argv, cwd, env, run_dir):
        seen.update(env, head=_git(cwd, "rev-parse", "--abbrev-ref", "HEAD"))
        (run_dir / "run.json").write_bytes(b'{"mutants": 0}')
        return 0, b'{"mutants": 0}'

    monkeypatch.setattr(ms, "_run_engine", engine)
    monkeypatch.setenv(ms.TREES_ENV, str(tmp_path / "trees"))
    assert ms.main(["run", "--repo", str(side), "--branch", "side", "--base", "main", "--tests",
                    TEST, "--list", "--runs-dir", str(tmp_path / "runs")]) == 0
    assert seen["head"] == "HEAD"
    assert seen[mc.RESULT_BRANCH_ENV] == "side"


def test_a_branch_passed_by_the_starter_is_used_and_not_inherited_by_the_tests(side):
    (side / TEST).write_text(
        CHECKS + "\n\ndef test_env():\n    import os\n"
                 f"    assert {mc.RESULT_BRANCH_ENV!r} not in os.environ\n", encoding="utf-8")
    _git(side, "checkout", "-q", "--detach")
    r, d = _check(side, "--changed-lines-only", **{mc.RESULT_BRANCH_ENV: "started-for"})
    assert d["status"] == "survivors", r.stdout + r.stderr
    assert [x["branch"] for x in _rows(side)] == ["started-for"]


def test_a_detached_checkout_with_no_starter_has_no_branch(side):
    _git(side, "checkout", "-q", "--detach")
    _check(side)
    assert [x["branch"] for x in _rows(side)] == [None]


COMMENT = SOURCE + "# a line that holds nothing to break\n"     # the only change against HEAD
STOPPED = ["--max-hours", "0.0000001"]


@pytest.mark.parametrize("args, source, status", [
    (["--list"], SOURCE, "ok"),
    (["--isolation-only"], SOURCE, "isolation_only"),
    ([], SOURCE.replace("not x", "x"), "error"),              # red baseline
    (STOPPED, SOURCE, "error"),                               # refused by its estimate
    (["--base", "HEAD"], COMMENT, "no_changed_mutants"),
    (["--base", "HEAD", "--changed-lines-only"], COMMENT, "no_changed_mutants"),
    ([*STOPPED, "--accept-estimate"], SOURCE, "incomplete"),  # stopped before its first break
], ids=["list", "isolation-only", "red-baseline", "refused", "no-break-default",
        "no-break-changed-lines", "stopped-before-the-first"])
def test_a_run_that_tried_no_break_leaves_no_row(side, args, source, status):
    """A reader takes the first row of a file as its first run, so a row with nothing tried
    would stand in the place of the run that did try breaks (Codex round 1, F1)."""
    (side / TARGET).write_text(source, encoding="utf-8")
    _, d = _check(side, *args)
    assert d["status"] == status, d
    assert _rows(side) == []


def _result(**over):
    return {"started_at": "2026-01-01T00:00:00+00:00", "run_commit": "c", "target": TARGET,
            "scope": {"mode": "diff"}, "status": "incomplete", "killed": 1, "survived": 2,
            "allowlisted": 4, "timed_out": 8, "unfinished": 16,
            "survivors": [{"key": "k1", "line": 1, "op": "Gt"}, {"key": "k2", "line": 2}], **over}


def test_tried_counts_every_break_with_a_verdict_and_not_the_unfinished_ones(tmp_path, monkeypatch):
    path = tmp_path / "new" / "rows.jsonl"
    monkeypatch.setenv(mc.RESULT_ROWS_ENV, str(path))
    mc.add_result_row(_result(), "b")
    row = json.loads(path.read_text())
    assert {k: row[k] for k in ("tried", "missed", "allowlisted", "timed_out", "unfinished")} == \
        {"tried": 15, "missed": 2, "allowlisted": 4, "timed_out": 8, "unfinished": 16}
    assert row["missed_list"] == [{"key": "k1", "line": 1}, {"key": "k2", "line": 2}]


def test_runs_that_end_at_the_same_moment_each_leave_a_whole_line(tmp_path):
    """8 processes, released together, 50 rows each; one row is about 60 KB."""
    path, go = tmp_path / "rows.jsonl", tmp_path / "go"
    script = tmp_path / "writer.py"
    script.write_text(
        f"import os, sys, time\nsys.path.insert(0, {str(REPO_ROOT / 'tools')!r})\n"
        "import mutation_check as mc\n"
        f"r = {_result()!r}\nr['survivors'] = [{{'key': 'k' * 40, 'line': 1}}] * 1000\n"
        f"print('ready', flush=True)\nwhile not os.path.exists({str(go)!r}): time.sleep(0.001)\n"
        "for _ in range(50): mc.add_result_row(r, sys.argv[1])\n", encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, str(script), str(n)], stdout=subprocess.PIPE,
                              env=_env(**{mc.RESULT_ROWS_ENV: str(path)})) for n in range(8)]
    for p in procs:
        assert p.stdout.readline() == b"ready\n"
    go.touch()
    assert [p.wait(timeout=60) for p in procs] == [0] * 8
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert sorted(r["branch"] for r in rows) == sorted(str(n) for n in range(8) for _ in range(50))


def test_a_row_that_cannot_be_written_is_said_and_changes_nothing(side, tmp_path):
    _, plain = _check(side)
    blocked = tmp_path / "a-file" / "rows.jsonl"
    blocked.parent.write_text("")
    r, d = _check(side, **{mc.RESULT_ROWS_ENV: str(blocked)})
    assert r.returncode == 2 and d["survivors"] == plain["survivors"]
    assert f"no result row written to {blocked}" in r.stderr


def test_no_test_writes_into_the_real_file():
    """tests/conftest.py names a throwaway file, for this process and all it starts."""
    real = Path(vault_paths.main_checkout(REPO_ROOT)) / ROWS
    assert Path(os.environ[mc.RESULT_ROWS_ENV]) != real
