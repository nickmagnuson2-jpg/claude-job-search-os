"""mutation_check: a run estimated past --max-hours is refused before its first mutant, a run
whose real pace is too slow stops at the pace check, the time limit grows with the mapped
files, and a target under a main checkout's output/ is refused (swarm 122326 S1).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "mutation_check.py"
sys.path.insert(0, str(ROOT / "tools"))
import mutation_check as mc  # noqa: E402

SUBJECT = ("def classify(n):\n    if n > 0:\n        return 'pos'\n    if n < -5:\n"
           "        return 'low'\n    return 'neg'\n")
TESTS = ("import sys; sys.path.insert(0, r'{tools}')\n"
         "with open(r'{counter}', 'a') as fh:\n    fh.write('x')\n"
         "from subject import classify\n"
         "def test_pos(): assert classify(1) == 'pos' and classify(0) == 'neg'\n"
         "def test_low(): assert classify(-6) == 'low' and classify(-5) == 'neg'\n")


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "scripts").mkdir(parents=True)
    (root / "tools" / "subject.py").write_text(SUBJECT)
    (root / "tests" / "scripts" / "test_subject.py").write_text(
        TESTS.format(tools=root / "tools", counter=tmp_path / "passes"))
    return root


def _run(root: Path, *flags: str, patch: str = "", target: str = "tools/subject.py"):
    """The real tool in its own process. `patch` sets module constants first, so a test needs
    no slow suite and the tool needs no test-only option."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "MUTATION_")) and k != "CLAUDECODE"}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT=str(root),
               MUTATION_BACKUP_DIR=str(root.parent / "backups"))
    code = (f"import sys; sys.path.insert(0, {str(ROOT / 'tools')!r})\n"
            f"import mutation_check as mc\n{patch}\n"
            f"sys.argv = ['mutation_check.py', {target!r}, '--json', *{list(flags)!r}]\n"
            "sys.exit(mc.main())\n")
    p = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                       capture_output=True, text=True)
    assert p.stdout.strip(), p.stderr
    return p.returncode, json.loads(p.stdout), p.stderr


def _passes(root: Path) -> int:
    return len((root.parent / "passes").read_text())


def _clean(root: Path) -> bool:
    """The target is back and no backup of it is left."""
    left = list((root.parent / "backups").glob("*" + mc.backup_path(Path("x")).suffix))
    return (root / "tools" / "subject.py").read_text() == SUBJECT and not left


# ---------------------------------------------------------------- the estimate
def test_refuses_run_projected_past_max_hours(repo):
    rc, out, _ = _run(repo, "--whole-file", "--max-hours", "0.0001")
    assert rc == 1 and out["code"] == "run_projected_past_max_hours", out
    assert out["tests"] == [str(repo / "tests" / "scripts" / "test_subject.py")]
    assert out["mutants"] > 3 and out["max_hours"] == 0.0001
    assert out["estimate_seconds"] == pytest.approx(
        out["baseline_seconds"] * (out["mutants"] + 1), abs=0.1)
    assert "--accept-estimate" in out["message"] and "estimated" in out["message"]
    assert _passes(repo) == 1, "only the baseline may have run"
    assert _clean(repo)


@pytest.mark.parametrize("flags", [
    ["--max-hours", "1"], [], ["--max-hours", "0.0001", "--accept-estimate"],
], ids=["inside the limit", "no limit", "accepted"])
def test_other_runs_start(repo, flags):
    rc, out, _ = _run(repo, "--whole-file", *flags)
    assert out.get("code") is None and out["estimate_seconds"] > 0, out
    assert _passes(repo) > 1


@pytest.mark.parametrize("baseline,mutants,line_map,want", [
    (10.0, 5, False, 60.0), (10.0, 5, True, 70.0), (10.0, 0, True, 0.0), (0.0, 5, False, 0.0),
])
def test_estimate_counts_the_passes_besides_the_mutants(baseline, mutants, line_map, want):
    assert mc.estimate_run(baseline, mutants, line_map) == want


@pytest.mark.parametrize("seconds_over,refused", [(0, False), (1, True)])
def test_the_limit_itself_is_allowed(seconds_over, refused):
    args = SimpleNamespace(max_hours=1.0, accept_estimate=False)
    got = mc.estimate_refusal(args, 3600 / 10 + seconds_over, 9, False, [])
    assert (got is not None) == refused, got


def test_list_shows_the_mutants_and_times_nothing(repo):
    rc, out, _ = _run(repo, "--whole-file", "--list", "--max-hours", "0.0001")
    assert rc == 0 and out["mutants"] == len(out["catalog"]) > 3
    assert not (repo.parent / "passes").exists()


def _with_a_changed_test(root: Path) -> str:
    """A committed base, then a new test and no code change: the scope needs the line map."""
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    t = root / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text() + "def test_more(): assert classify(9) == 'pos'\n")
    return _git(root, "rev-parse", "HEAD")


def test_a_scope_that_needs_the_line_map_is_checked_after_it(repo):
    base = _with_a_changed_test(repo)
    rc, out, _ = _run(repo, "--base", base, "--max-hours", "0.0001")
    assert rc == 1 and out["code"] == "run_projected_past_max_hours", out
    assert 0 < out["mutants"], "refused on the final scope, not on the empty code diff"
    assert out["estimate_seconds"] == pytest.approx(
        out["baseline_seconds"] * (out["mutants"] + 2), abs=0.1)
    assert _clean(repo)


# Any mutant at all is over any limit, and an empty scope is not: the first estimate (no
# changed code line) passes and the one after the line map refuses, on a machine of any speed.
OVER = "mc.PROGRESS_EVERY = 1; mc.estimate_run = lambda b, n, m: 1e9 if n else 0.0"


def test_a_refusal_after_the_line_map_runs_no_mutant(repo):
    base = _with_a_changed_test(repo)
    rc, out, err = _run(repo, "--base", base, "--max-hours", "1", patch=OVER)
    assert rc == 1 and out["code"] == "run_projected_past_max_hours" and out["mutants"], out
    assert "mutants run" not in err, err
    assert _clean(repo)


def test_a_changed_test_run_inside_the_limit_measures_its_mutants(repo):
    base = _with_a_changed_test(repo)
    rc, out, err = _run(repo, "--base", base, "--max-hours", "1", patch="mc.PROGRESS_EVERY = 1")
    assert out.get("code") is None, out
    assert out["killed"] + out["survived"] == out["scope"]["mutants_in_scope"] > 0, out
    assert "mutants run" in err, "the line the refusal test looks for is not printed"


def test_an_edited_target_is_reported_even_when_the_estimate_would_refuse(repo):
    base = _with_a_changed_test(repo)
    target = repo / "tools" / "subject.py"
    t = repo / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text() + "def test_other_session():\n    import os\n"
                 f"    p = r'{target}'\n"
                 "    if os.environ.get('MUTATION_CHECK_ACTIVE') and '# edit' not in "
                 "open(p).read():\n        open(p, 'a').write('# edit\\n')\n")
    rc, out, _ = _run(repo, "--base", base, "--max-hours", "1", patch=OVER)
    assert rc == 1 and out["code"] == "target_diverged", out
    assert target.read_text() == SUBJECT + "# edit\n"


def test_a_changed_line_scope_is_refused_before_the_probe(repo):
    base = _with_a_changed_test(repo)
    (repo / "tools" / "subject.py").write_text(SUBJECT.replace("-5", "-4"))
    t = repo / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text().replace("classify(-6)", "classify(-5)")
                 .replace("classify(-5) == 'neg'", "classify(-4) == 'neg'"))
    rc, out, _ = _run(repo, "--base", base, "--max-hours", "0.0001")
    assert rc == 1 and out["code"] == "run_projected_past_max_hours", out
    assert _passes(repo) == 1, "the probe or the line map ran before the refusal"


# ---------------------------------------------------------------- the pace check
PACE = [
    # (done, total, setup, loop seconds, max_hours, stopped): the limit is 1 h, margin 1.25
    ("on pace", 25, 100, 0, 1000, 1.0, False),
    ("exactly at the margin", 25, 100, 0, 1125, 1.0, False),
    ("over the margin", 25, 100, 0, 1126, 1.0, True),
    ("setup counts", 25, 100, 200, 1100, 1.0, True),
    ("before the check", 24, 100, 0, 9000, 1.0, False),
    ("after the check", 26, 100, 0, 9000, 1.0, False),
    ("no limit", 25, 100, 0, 9000, None, False),
    ("nothing done", 0, 100, 0, 9000, 1.0, False),
]


@pytest.mark.parametrize("name,done,total,setup,loop,limit,stopped", PACE,
                         ids=[c[0] for c in PACE])
def test_pace_table(name, done, total, setup, loop, limit, stopped):
    got = mc.pace_stop(done, total, setup, loop, limit)
    assert (got is not None) == stopped, got
    if stopped:
        assert got["after_mutants"] == 25
        assert got["projected_seconds"] == setup + loop * total / done
        assert "projection" in got["note"] and "25 of 100" in got["note"]


def test_a_pace_stop_is_incomplete_and_restores_the_target(repo):
    """The estimate is accepted, one mutant is measured, and its pace is over the limit. The
    margin is lowered so that the pace check fires before the --max-hours stop can."""
    rc, out, err = _run(repo, "--whole-file", "--max-hours", "0.01", "--accept-estimate",
                        patch="mc.PACE_AFTER = 1; mc.PACE_MARGIN = 0.0001")
    assert rc == 2 and out["status"] == "incomplete", out
    assert out["pace_stop"]["after_mutants"] == 1 and out["pace_stop"]["projected_seconds"] > 0
    assert out["killed"] + out["survived"] + out["timed_out"] == 1
    assert out["unfinished"] == out["scope"]["mutants_in_scope"] - 1 > 0
    assert len(out["unfinished_mutants"]) == out["unfinished"]
    assert out["target_restored"] is True and _clean(repo)
    assert "stopped after 1/" in err and "a projection" in err


def test_a_run_on_pace_records_no_pace_stop(repo):
    rc, out, _ = _run(repo, "--whole-file", "--max-hours", "1", patch="mc.PACE_AFTER = 1")
    assert out["pace_stop"] is None and out["unfinished"] == 0, out


# ---------------------------------------------------------------- the time limit
@pytest.mark.parametrize("files,limit", [(1, 300), (25, 300), (26, 312), (101, 1212)])
def test_the_default_limit_grows_with_the_mapped_files(files, limit):
    assert mc.default_timeout(files) == limit


@pytest.mark.parametrize("flags,limit", [([], 700), (["--timeout", "90"], 90)],
                         ids=["default", "explicit"])
def test_the_run_uses_the_limit_of_its_file_count(repo, flags, limit):
    rc, out, _ = _run(repo, "--whole-file", *flags, patch="mc.TIMEOUT_PER_FILE = 700")
    assert out["timeout"] == limit, out


# ---------------------------------------------------------------- output/ of a checkout
def _nested(tmp_path, where: str, marker: str) -> Path:
    """A clone at <main>/<where>/tree; `marker` says what <main>/.git is."""
    main = tmp_path / "main"
    tree = main / where / "tree"
    (tree / "tools").mkdir(parents=True)
    (tree / ".git").mkdir()
    (tree / "tools" / "subject.py").write_text(SUBJECT)
    if marker == "dir":
        (main / ".git").mkdir()
    elif marker == "file":
        (main / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n")
    return tree


OUTPUT = [
    ("a clone in output/", "output/swarm/s8", "dir", True),
    ("directly in output/", "output", "dir", True),
    ("a clone elsewhere in the checkout", "scratch", "dir", False),
    ("output/ of a linked worktree", "output", "file", False),
    ("output/ of no repository", "output", "none", False),
]


@pytest.mark.parametrize("name,where,marker,refused", OUTPUT, ids=[c[0] for c in OUTPUT])
def test_a_target_under_output_is_refused(tmp_path, name, where, marker, refused):
    tree = _nested(tmp_path, where, marker)
    got = mc.output_dir_refusal(tree / "tools" / "subject.py")
    assert (got is not None) == refused, got
    if refused:
        assert got["code"] == "target_under_output"
        assert "claude-worktrees" in got["message"]


def test_the_output_refusal_stops_a_run_but_not_a_list(tmp_path):
    tree = _nested(tmp_path, "output", "dir")
    t = tree / "tests" / "scripts" / "test_subject.py"
    t.parent.mkdir(parents=True)
    t.write_text(TESTS.format(tools=tree / "tools", counter=tmp_path / "passes"))
    rc, out, _ = _run(tree, "--whole-file")
    assert rc == 1 and out["code"] == "target_under_output", out
    assert not (tmp_path / "passes").exists()
    rc, out, _ = _run(tree, "--whole-file", "--list")
    assert rc == 0 and out["mutants"] > 0, out
