#!/usr/bin/env python3
"""tools/check_heavy_grant.py (staged by swarm 112926b S8): a mutation run or a full suite
started from a Bash call needs a fresh grant written by tools/heavy_grant.py for its worktree.

Install path: tests/scripts/test_check_heavy_grant.py. Before install, point it at the staged
hook with STAGED_HOOKS_DIR=<staging dir> and at the branch's tools/ with S8_TOOLS=<worktree>/tools.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S8_TOOLS", ROOT / "tools"))
HOOK = Path(os.environ.get("STAGED_HOOKS_DIR", TOOLS)) / "check_heavy_grant.py"
sys.path.insert(0, str(TOOLS))
import heavy_grant as hg  # noqa: E402


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    lock = tmp_path / "locks"
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(lock))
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
    other = tmp_path / "other"
    _git(main, "worktree", "add", "-q", "-b", "o", str(other))
    # v2: the hook enforces only while the organizer's gate is on (Fable r2 F1); every test
    # below runs under an open gate unless it turns it off itself.
    from datetime import datetime, timedelta
    hg.gate_on(main, until=datetime.now().astimezone() + timedelta(hours=2), by="org-test")
    return {"main": main.resolve(), "wt": wt.resolve(), "other": other.resolve(), "lock": lock}


def hook(repo, command, cwd=None, tool="Bash", raw=None):
    payload = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd or repo["wt"])})
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "JOBSEARCH_LOCK_DIR": str(repo["lock"]),
           "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, timeout=60)
    return p.returncode, p.stderr


def grant(where, kind="mutation"):
    hg.grant(kind, where, mem_free_pct=55, load1=3.0, by="org-test", minutes=20)


MUT = "PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py tools/x.py --max-hours 2"
SUITE = "PYTHONIOENCODING=utf-8 python3 tools/suite_record.py run --branch b"


# ------------------------------------------------------------------ blocks (the control)

@pytest.mark.parametrize("cmd", [
    MUT,
    SUITE,
    "python3 tools/mutation_sweep.py --targets a",
    "tools/mutation_check.py tools/x.py",
    "timeout 600 python3 tools/mutation_check.py tools/x.py",
    "nice -n 5 python3 -u tools/mutation_check.py tools/x.py",
    "python3.14 -X utf8 tools/suite_record.py run",
    "cd . && " + MUT,
    "bash -c 'python3 tools/suite_record.py run --branch b'",
    "echo $(python3 tools/mutation_check.py tools/x.py)",
    "eval python3 tools/mutation_check.py tools/x.py",
    "true; " + SUITE + " 2>&1 | tail -5",
    "out=$(PYTHONIOENCODING=utf-8 nice -n 10 python3 tools/mutation_check.py tools/x.py 2>&1); echo $out",
    "T=$(python3 tools/mutation_check.py tools/x.py --list | head -3)",
])
def test_blocks_a_heavy_job_with_no_grant(repo, cmd):
    code, err = hook(repo, cmd)
    assert code == 2, (cmd, err)
    assert "heavy_grant.py grant --kind" in err and str(repo["wt"]) in err


@pytest.mark.parametrize("cmd", [
    "TOOL=~/wt/tools/mutation_check.py; cd . && nice -n 10 python3 $TOOL tools/x.py --json",
    "M=/abs/tools/mutation_check.py && MUTATION_REPO_ROOT=$PWD python3 ${M} tools/x.py",
    "S=tools; python3 $S/suite_record.py run --branch b",
])
def test_blocks_a_script_named_through_a_variable_set_on_the_line(repo, cmd):
    """Restraint replay 2026-11-29: 6 real mutation runs were written this way."""
    assert hook(repo, cmd)[0] == 2, cmd


def test_an_unset_variable_is_not_guessed(repo):
    assert hook(repo, "python3 $TOOL tools/x.py")[0] == 0


def test_a_self_referencing_substitution_is_not_a_heavy_job(repo):
    """Replay 2026-11-29: `C=$(eval echo $C)` expanded into itself and hit the depth limit."""
    cmd = ("C=$(grep -oE 'CONF=\"[^\"]+\"' tools/b.sh | head -1); C=$(eval echo $C); "
           "G=$(eval echo \"$G\"); echo \"$C $G\"")
    code, err = hook(repo, cmd)
    assert code == 0, err


def test_a_fresh_grant_lets_it_run(repo):
    grant(repo["wt"])
    assert hook(repo, MUT)[0] == 0
    grant(repo["wt"], kind="suite")
    assert hook(repo, SUITE)[0] == 0


def test_a_grant_of_the_other_kind_does_not_cover(repo):
    grant(repo["wt"], kind="suite")
    assert hook(repo, MUT)[0] == 2


def test_a_grant_for_another_worktree_does_not_cover(repo):
    grant(repo["other"])
    assert hook(repo, MUT)[0] == 2


def test_cd_moves_the_worktree_the_grant_must_name(repo):
    grant(repo["wt"])
    code, err = hook(repo, f"cd {repo['other']} && {MUT}")
    assert code == 2 and str(repo["other"]) in err
    grant(repo["other"])
    assert hook(repo, f"cd {repo['other']} && {MUT}")[0] == 0


def test_suite_repo_root_names_the_worktree(repo):
    grant(repo["wt"], kind="suite")
    cmd = f"python3 tools/suite_record.py run --branch o --repo-root {repo['other']}"
    assert hook(repo, cmd)[0] == 2
    grant(repo["other"], kind="suite")
    assert hook(repo, cmd)[0] == 0


def test_an_expired_grant_does_not_cover(repo):
    from datetime import datetime, timedelta
    hg.grant("mutation", repo["wt"], mem_free_pct=55, load1=3.0, by="org-test", minutes=5,
             now=datetime.now().astimezone() - timedelta(minutes=6))
    assert hook(repo, MUT)[0] == 2


# ------------------------------------------------------------------ passes (restraint)

@pytest.mark.parametrize("cmd", [
    "python3 tools/suite_record.py status",
    "python3 tools/suite_record.py check --tip abc",
    "python3 tools/mutation_check.py --help",
    "python3 tools/suite_record.py run --help",
    "grep -n mutation_check.py tools/*.py",
    "rg 'python3 tools/mutation_check.py' docs/",
    "echo \"python3 tools/suite_record.py run\"",
    "git commit -qm 'run tools/mutation_check.py later'",
    "cat <<'EOF'\npython3 tools/mutation_check.py tools/x.py\nEOF",
    "python3 -m pytest -q tests/scripts/test_mutation_check.py",
    "python3 tools/design_checklist.py mutation-record --branch b --from x.json",
    "python3 -c 'import mutation_check'",
    "ls tools/ | grep suite_record",
])
def test_does_not_block_what_is_not_a_heavy_run(repo, cmd):
    code, err = hook(repo, cmd)
    assert code == 0, (cmd, err)


def test_other_tools_and_unreadable_payloads_pass(repo):
    assert hook(repo, MUT, tool="Write")[0] == 0
    assert hook(repo, MUT, raw="not json")[0] == 0


def test_the_hook_reads_grants_only_through_heavy_grant():
    """One definition: the hook imports fresh_grant and never names the grants file."""
    src = HOOK.read_text(encoding="utf-8")
    assert "from heavy_grant import fresh_grant" in src
    assert "grants.jsonl" not in src and "GRANTS" not in src


# ------------------------------------------------------------------ v2 (Fable r2 F1, F2, F6)

def test_gate_off_lets_every_heavy_job_through(repo):
    """F1: outside a swarm run the owner's own sessions are never blocked (the /standup step
    that runs mutation_sweep.py --targets)."""
    hg.gate_off(repo["main"], by="org-test")
    for cmd in (MUT, SUITE, "python3 tools/mutation_sweep.py --targets"):
        assert hook(repo, cmd)[0] == 0, cmd


def test_no_gate_file_lets_every_heavy_job_through(repo):
    (repo["main"] / hg.GATE).unlink()
    assert hook(repo, MUT)[0] == 0


def test_an_expired_gate_lets_it_through(repo):
    from datetime import datetime, timedelta
    past = datetime.now().astimezone() - timedelta(minutes=10)
    hg.gate_on(repo["main"], until=past + timedelta(minutes=5), by="org-test", now=past)
    assert hook(repo, MUT)[0] == 0


def test_outside_a_checkout_nothing_is_enforced(repo, tmp_path):
    loose = tmp_path / "loose"
    loose.mkdir()
    assert hook(repo, MUT, cwd=loose)[0] == 0


@pytest.mark.parametrize("cmd", [
    "python3 tools/suite_record.py --repo-root {other} run --branch o",
    "python3 tools/suite_record.py --repo-root={other} run --branch o",
])
def test_suite_record_global_repo_root_before_run_is_a_suite(repo, cmd):
    """F2: the option value before the subcommand is not the subcommand."""
    c = cmd.format(other=repo["other"])
    code, err = hook(repo, c)
    assert code == 2 and str(repo["other"]) in err, err
    grant(repo["other"], kind="suite")
    assert hook(repo, c)[0] == 0


def test_suite_record_status_with_repo_root_is_not_a_suite(repo):
    assert hook(repo, f"python3 tools/suite_record.py --repo-root {repo['wt']} status")[0] == 0


def test_cd_to_the_checkout_toplevel_substitution_is_the_same_worktree(repo):
    """F6: `cd $(git rev-parse --show-toplevel)` stays in the session's worktree."""
    cmd = "cd $(git rev-parse --show-toplevel) && " + MUT
    assert hook(repo, cmd)[0] == 2
    grant(repo["wt"])
    assert hook(repo, cmd)[0] == 0


def test_cd_with_an_environment_variable_is_expanded(repo, monkeypatch):
    monkeypatch.setenv("S8WT", str(repo["other"]))
    cmd = "cd $S8WT && " + MUT
    code, err = hook(repo, cmd)
    assert code == 2 and str(repo["other"]) in err, err
    grant(repo["other"])
    assert hook(repo, cmd)[0] == 0


def test_cd_to_a_directory_known_only_at_run_time_needs_a_grant_in_any_worktree(repo):
    cmd = "cd $(cat .wt-path) && " + MUT
    code, err = hook(repo, cmd)
    assert code == 2 and "set at run time" in err, err
    grant(repo["other"])              # any worktree of this repository
    assert hook(repo, cmd)[0] == 0
