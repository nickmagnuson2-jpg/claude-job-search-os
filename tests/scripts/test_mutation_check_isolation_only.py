"""--isolation-only: the isolation pass alone, for a hand-mutation record (iso-only-1220).

A hand record takes only the isolation pass from its isolation_run (Q218 b,
tools/design_checklist.py). Before this mode the only way to get one was a full mutation
run, which for a test-file target mutated the whole file: on 2026-12-20 a run on an
847-line corpus test held a mutation slot to its 2 h cap and ended 'incomplete', a status
design_checklist refuses. This mode builds the same run identity and baseline, runs no
mutant, and writes status 'isolation_only'. The isolation pass's own outcomes still win.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mutation_check import _isolation_timeout, _killing_tiny_repo, _run  # noqa: E402


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _alone_fails_repo(tmp_path):
    """A test that passes inside the run (MUTATION_CHECK_ACTIVE set) and fails alone."""
    tool = _killing_tiny_repo(tmp_path)
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import os\nimport sample_tool\n\n\ndef test_f():\n"
        "    assert os.environ.get('MUTATION_CHECK_ACTIVE')\n"
        "    assert sample_tool.f(2) is True\n", encoding="utf-8")
    return tool


# One row per isolation outcome: (repo maker, extra args, exit code, status, failures).
@pytest.mark.parametrize("make,extra,rc,status,fails", [
    (_killing_tiny_repo, [], 0, "isolation_only", []),
    (_alone_fails_repo, [], 2, "isolation_failed", ["test_sample_tool.py"]),
    (lambda t: _killing_tiny_repo(t, "timed_out"), _isolation_timeout("timed_out"), 2,
     "isolation_unmeasured", []),
], ids=["clean", "fails_alone", "timed_out_alone"])
def test_isolation_only_status_follows_the_isolation_pass(tmp_path, make, extra, rc, status,
                                                          fails):
    tool = make(tmp_path)
    before = _sha(tool)
    r = _run([str(tool), "--isolation-only", "--json", *extra], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    d = json.loads(r.stdout)
    assert d["status"] == status, d
    assert r.returncode == rc, d
    assert [Path(x).name for x in d["isolation_failures"]] == fails
    # No mutant ran, and the target is byte-identical after the run.
    assert d["killed"] == 0 and d["survived"] == 0 and d["unfinished"] == 0, d
    assert d["scope"]["mutants_in_scope"] == 0, d["scope"]
    assert _sha(tool) == before
    # The identity a hand record's isolation_run is checked against is still written.
    for k in ("target", "tests", "run_commit", "blobs", "target_matched_head_at_start"):
        assert k in d, k


def test_isolation_only_implies_the_isolation_pass(tmp_path):
    """Without --isolation on the command line, the isolation fields are still written."""
    tool = _killing_tiny_repo(tmp_path)
    r = _run([str(tool), "--isolation-only", "--json"], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    d = json.loads(r.stdout)
    assert d["isolation_failures"] == [], d


def test_a_full_run_still_writes_ok_not_isolation_only(tmp_path):
    """Control: the new status belongs to the new mode only."""
    tool = _killing_tiny_repo(tmp_path)
    r = _run([str(tool), "--isolation", "--json"], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    d = json.loads(r.stdout)
    assert d["status"] == "ok" and d["killed"] > 0, d


@pytest.mark.parametrize("flag", ["--list", "--strict"])
def test_isolation_only_refuses_flags_that_say_nothing_in_it(tmp_path, flag):
    tool = _killing_tiny_repo(tmp_path)
    r = _run([str(tool), "--isolation-only", flag, "--json"], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    assert r.returncode == 2, (r.stdout, r.stderr)
    # The mode's own refusal, not argparse's "unrecognized arguments" for an unknown flag.
    assert f"--isolation-only runs no mutant, so {flag} says nothing" in r.stderr, r.stderr
    assert not r.stdout.strip()


def _shell_target_repo(tmp_path, body):
    """A repo whose target is a shell script: ast.parse cannot read it (org-4 ruling
    2026-12-21 08:44: a hand record of tools/backup-data.sh needs its isolation pass)."""
    _killing_tiny_repo(tmp_path)
    sh = tmp_path / "tools" / "sample.sh"
    sh.write_text(body, encoding="utf-8")
    t = tmp_path / "tests" / "scripts" / "test_sample_sh.py"
    t.write_text("from pathlib import Path\n\n\ndef test_sh():\n"
                 "    p = Path(__file__).resolve().parents[2] / 'tools' / 'sample.sh'\n"
                 "    assert 'echo' in p.read_text()\n", encoding="utf-8")
    return sh, t


# One row per spelling of a target ast.parse cannot read.
@pytest.mark.parametrize("body", [
    "#!/bin/bash\nset -euo pipefail\necho \"$1\"\n",
    "#!/bin/sh\nif [ -n \"$1\" ]; then echo x; fi\n",
    "echo $(( 1 + ))\n",
], ids=["bash_script", "sh_if_then_fi", "not_python_at_all"])
def test_isolation_only_runs_on_a_target_python_cannot_parse(tmp_path, body):
    sh, t = _shell_target_repo(tmp_path, body)
    before = _sha(sh)
    r = _run([str(sh), "--tests", str(t), "--isolation-only", "--json"], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    d = json.loads(r.stdout)
    assert d["status"] == "isolation_only", d
    assert r.returncode == 0, d
    assert [Path(x).name for x in d["isolation_failures"]] == [], d
    assert d["killed"] == 0 and d["scope"]["mutants_in_scope"] == 0, d
    assert _sha(sh) == before


def test_a_mutating_run_still_refuses_a_target_python_cannot_parse(tmp_path):
    """Control: only --isolation-only skips the parse; a run that builds mutants needs it."""
    sh, t = _shell_target_repo(tmp_path, "#!/bin/bash\necho \"$1\"\n")
    r = _run([str(sh), "--tests", str(t), "--isolation", "--json"], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    d = json.loads(r.stdout)
    assert r.returncode == 1 and d["status"] == "error", d
    assert d["message"].startswith("unparseable"), d


def _self_copy_repo(tmp_path):
    """A throwaway repo holding a COPY of mutation_check.py, so the copy is its own SELF.

    Never the live tool: the refusal exists because a mutant written into the running
    tool corrupted two files on 2026-08-19."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    # swarm_events (and its inbox_lock): main() reads the swarm's end before any run starts.
    for name in ("mutation_check.py", "vault_paths.py", "conftest_guard.py", "swarm_events.py",
                 "inbox_lock.py"):
        (tmp_path / "tools" / name).write_bytes((REPO_ROOT / "tools" / name).read_bytes())
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    t = tmp_path / "tests" / "scripts" / "test_self_copy.py"
    t.write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    return tmp_path / "tools" / "mutation_check.py", t


@pytest.mark.parametrize("mode,rc,status", [
    ("--isolation-only", 0, "isolation_only"),   # writes no mutant, so its own file is safe
    ("--isolation", 1, "error"),                 # control: a mutating run still refuses
], ids=["isolation_only", "mutating_run"])
def test_self_target_is_allowed_only_in_isolation_only(tmp_path, mode, rc, status):
    import os
    import subprocess
    copy, t = _self_copy_repo(tmp_path)
    before = _sha(copy)
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE",
                        "MUTATION_CACHE_DIR")}
    env.update({"PYTHONIOENCODING": "utf-8", "MUTATION_REPO_ROOT": str(tmp_path),
                "MUTATION_BACKUP_DIR": str(tmp_path / "_bakstore")})
    r = subprocess.run([sys.executable, str(copy), str(copy), "--tests", str(t), mode,
                        "--json"], capture_output=True, text=True, cwd=str(tmp_path), env=env)
    d = json.loads(r.stdout)
    assert d["status"] == status, d
    assert r.returncode == rc, d
    if status == "error":
        assert d["code"] == "self_mutation_refused", d
    else:
        assert d["isolation_failures"] == [] and d["killed"] == 0, d
    assert _sha(copy) == before
