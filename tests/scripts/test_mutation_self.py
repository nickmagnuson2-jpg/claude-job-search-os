"""tools/mutation_self.py: a tool-made mutation record for tools/mutation_check.py itself.

mutation_check.py refuses to mutate the file it runs from (SELF). mutation_self.py runs a
PINNED engine copy from one detached checkout against the target in another, so the two
are never the same file, and records the run through the record writer. These tests use a
fixture repo whose tools/mutation_check.py is a stub engine and a stub writer, so no real
mutation run happens here.
"""
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_self.py"

STUB_ENGINE = r'''
import json, os, sys
from pathlib import Path
mode = os.environ.get("STUB_MODE", "ok")
root = Path(os.environ.get("MUTATION_REPO_ROOT", "."))
log = os.environ.get("STUB_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "file": __file__,
                            "root": os.environ.get("MUTATION_REPO_ROOT"),
                            "backup": os.environ.get("MUTATION_BACKUP_DIR"),
                            "inherited": sorted(k for k in os.environ if k in (
                                "MUTATION_IN_WORKTREE_CHILD", "MUTATION_TREE_LOCK_HELD",
                                "MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE",
                                "MUTATION_CACHE_DIR"))}) + "\n")
sys.stderr.write("stub-engine-stderr\n")
sys.stderr.flush()
if os.environ.get("STUB_WAIT_FOR"):
    import time
    end = time.time() + 20
    while not os.path.exists(os.environ["STUB_WAIT_FOR"]):
        if time.time() > end:
            sys.exit("nobody read the progress line while the engine ran")
        time.sleep(0.02)
target = root / sys.argv[1]
if mode == "dirty":
    target.write_text(target.read_text() + "# left mutated\n")
bdir = Path(os.environ.get("MUTATION_BACKUP_DIR", "/nonexistent"))
if mode in ("lockfile", "stranded"):
    # The real engine leaves its flock file here on every run; that is not a backup.
    (bdir / "%2Fsome%2Ftree.mutation-run.lock").write_text("")
if mode == "stranded":
    (bdir / "%2Fsome%2Ftree%2Ftools%2Fmutation_check.py.mutation_backup").write_text("x")
if "--list" in sys.argv:
    print(json.dumps({"status": "ok", "target": sys.argv[1], "mutants": 7, "catalog": []},
                     indent=2))
elif mode == "survivors":
    print(json.dumps({"status": "survivors", "killed": 1, "survived": 1, "allowlisted": 0,
                      "survivors": [{"line": 2, "op": "Gt->GtE"}], "unfinished": 0,
                      "target_matched_head_at_start": True}))
    sys.exit(2)
elif mode == "refused":
    print(json.dumps({"status": "error", "code": "run_projected_past_max_hours",
                      "message": "too long"}))
    sys.exit(1)
elif mode == "notok":
    print(json.dumps({"status": "incomplete", "killed": 1, "survived": 0, "allowlisted": 0,
                      "survivors": [], "unfinished": 3}))
    sys.exit(2)
else:
    print(json.dumps({"status": "ok", "target": sys.argv[1], "killed": 2, "survived": 0,
                      "allowlisted": 0, "survivors": [], "unfinished": 0,
                      "target_matched_head_at_start": True,
                      "tests": ["tests/scripts/test_x.py"]}))
'''

STUB_WRITER = r'''
import json, os, sys
with open(os.environ["WRITER_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
if os.environ.get("WRITER_MODE") == "refuse":
    print(json.dumps({"status": "refused", "field": "from", "message": "stub refusal"}))
    sys.exit(2)
print(json.dumps({"status": "ok", "row": {}}))
'''


def _git(args, cwd):
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def fx(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tests" / "scripts").mkdir(parents=True)
    _git(["init", "-q", "-b", "main"], repo)
    _git(["config", "user.email", "t@example.com"], repo)
    _git(["config", "user.name", "t"], repo)
    (repo / "tools" / "mutation_check.py").write_text(STUB_ENGINE)
    (repo / "tests" / "scripts" / "test_x.py").write_text("def test_x():\n    assert True\n")
    _git(["add", "-A"], repo)
    _git(["commit", "-qm", "base"], repo)
    base = _git(["rev-parse", "HEAD"], repo)
    _git(["checkout", "-qb", "frozen"], repo)
    (repo / "tools" / "mutation_check.py").write_text(STUB_ENGINE + "# changed line\n")
    _git(["commit", "-qam", "change"], repo)
    tip = _git(["rev-parse", "HEAD"], repo)
    _git(["checkout", "-q", "main"], repo)
    frozen_wt = tmp_path / "frozen-wt"
    _git(["worktree", "add", "-q", str(frozen_wt), "frozen"], repo)
    writer = tmp_path / "writer.py"
    writer.write_text(STUB_WRITER)
    trees = tmp_path / "trees"
    trees.mkdir()
    return {"tmp": tmp_path, "repo": repo, "base": base, "tip": tip, "frozen_wt": frozen_wt,
            "writer": writer, "trees": trees, "runs": tmp_path / "runs",
            "stub_log": tmp_path / "stub.log", "writer_log": tmp_path / "writer.log"}


def _run(fx, *args, env_extra=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("MUTATION_") and k not in ("STUB_MODE",)}
    env.update({"PYTHONIOENCODING": "utf-8", "MUTATION_SELF_TREES_DIR": str(fx["trees"]),
                "STUB_LOG": str(fx["stub_log"]), "WRITER_LOG": str(fx["writer_log"])})
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                       cwd=str(fx["repo"]), env=env)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        out = {"_raw": r.stdout, "_err": r.stderr}
    return r.returncode, out


def _run_args(fx, *extra):
    return ["run", "--repo", str(fx["repo"]), "--branch", "frozen", "--base", fx["base"],
            "--tests", "tests/scripts/test_x.py", "--writer", str(fx["writer"]),
            "--runs-dir", str(fx["runs"]), *extra]


def _lines(p):
    return [json.loads(x) for x in Path(p).read_text().splitlines()] if Path(p).exists() else []


def _detached(fx, name):
    d = fx["tmp"] / name
    _git(["worktree", "add", "-q", "--detach", str(d), fx["tip"]], fx["repo"])
    return d


def test_refuses_a_self_target(fx):
    t = _detached(fx, "same")
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(t),
                                  "--engine", str(t / "tools" / "mutation_check.py")))
    assert rc == 2 and out.get("code") == "self_target", out
    assert not _lines(fx["stub_log"]) and not _lines(fx["writer_log"])


def test_refuses_an_engine_inside_the_target_tree(fx):
    t = _detached(fx, "outer")
    inner = t / "pinned"
    inner.mkdir()
    eng = inner / "mutation_check.py"
    eng.write_bytes((t / "tools" / "mutation_check.py").read_bytes())
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(t), "--engine", str(eng)))
    assert rc == 2 and out.get("code") == "self_target", out
    assert not _lines(fx["stub_log"])


def test_refuses_a_target_tree_on_a_branch(fx):
    # The frozen branch's own worktree is never mutated.
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(fx["frozen_wt"])))
    assert rc == 2 and out.get("code") == "target_tree_not_detached", out
    assert not _lines(fx["stub_log"])


def test_refuses_an_engine_that_is_not_the_pinned_blob(fx):
    other = fx["tmp"] / "elsewhere"
    other.mkdir()
    eng = other / "mutation_check.py"
    eng.write_text(STUB_ENGINE + "# changed line\n# hand edit\n")
    rc, out = _run(fx, *_run_args(fx, "--engine", str(eng)))
    assert rc == 2 and out.get("code") == "engine_not_pinned", out
    assert not _lines(fx["stub_log"])


def test_engine_runs_with_the_target_as_root_and_a_private_backup_dir(fx):
    rc, out = _run(fx, *_run_args(fx))
    assert rc == 0, out
    (call,) = _lines(fx["stub_log"])
    target_tree = Path(out["manifest"]["target_tree"])
    assert Path(call["cwd"]).resolve() == target_tree.resolve()
    assert Path(call["root"]).resolve() == target_tree.resolve()
    assert Path(call["file"]).resolve() != (target_tree / "tools" / "mutation_check.py").resolve()
    # Outside the main checkout: the engine's _test_env_base drops, by value, every variable
    # pointing into it, so a backup dir there never reaches the tests (r1 Grok F4, Fable F2).
    assert call["backup"]
    backup = Path(call["backup"]).resolve()
    assert not backup.is_relative_to(fx["repo"].resolve())
    assert backup.is_relative_to(fx["trees"].resolve())
    assert out["manifest"]["backup_dir"] == call["backup"]
    assert call["argv"][0] == "tools/mutation_check.py"
    assert "--changed-lines-only" in call["argv"] and fx["base"] in call["argv"]
    # C3 (120426 ready-by-morning design 8a): landing refuses a record with no isolation
    # result, so the self-record must run each mapped test file alone too.
    assert "--isolation" in call["argv"]
    assert call["argv"][call["argv"].index("--tests") + 1:] == ["tests/scripts/test_x.py"]


def test_records_through_the_writer_with_the_detached_target_tree(fx):
    rc, out = _run(fx, *_run_args(fx))
    assert rc == 0, out
    (w,) = _lines(fx["writer_log"])
    run_json = Path(out["run_dir"]) / "run.json"
    a = w["argv"]
    assert a[0] == "mutation-record"
    assert a[a.index("--branch") + 1] == "frozen"
    assert Path(a[a.index("--from") + 1]) == run_json
    assert Path(a[a.index("--worktree") + 1]).resolve() == Path(out["manifest"]["target_tree"]).resolve()
    assert a[a.index("--run-commit") + 1] == fx["tip"]
    m = json.loads((Path(out["run_dir"]) / "manifest.json").read_text())
    assert m["run_json_sha256"] == hashlib.sha256(run_json.read_bytes()).hexdigest()
    assert m["engine_sha256"] == hashlib.sha256(
        subprocess.run(["git", "show", f"{fx['tip']}:tools/mutation_check.py"],
                       cwd=fx["repo"], capture_output=True).stdout).hexdigest()
    assert m["writer_sha256"] == hashlib.sha256(fx["writer"].read_bytes()).hexdigest()
    assert m["tip"] == fx["tip"] and m["branch"] == "frozen"


def test_record_refuses_a_hand_edited_run_json(fx):
    rc, out = _run(fx, *_run_args(fx, "--no-record"))
    assert rc == 0, out
    assert not _lines(fx["writer_log"])
    run_json = Path(out["run_dir"]) / "run.json"
    d = json.loads(run_json.read_text())
    d["survived"], d["survivors"] = 0, []
    d["killed"] = 99
    run_json.write_text(json.dumps(d))
    rc, out2 = _run(fx, "record", "--repo", str(fx["repo"]), "--run-dir", out["run_dir"],
                    "--writer", str(fx["writer"]))
    assert rc == 2 and out2.get("code") == "run_json_modified", out2
    assert not _lines(fx["writer_log"])


def test_record_refuses_a_hand_mutation_json_even_with_a_matching_hash(fx):
    rc, out = _run(fx, *_run_args(fx, "--no-record"))
    assert rc == 0, out
    run_dir = Path(out["run_dir"])
    run_json = run_dir / "run.json"
    run_json.write_text(json.dumps({"kind": "hand-mutation", "status": "ok", "rows": []}))
    m = json.loads((run_dir / "manifest.json").read_text())
    m["run_json_sha256"] = hashlib.sha256(run_json.read_bytes()).hexdigest()
    (run_dir / "manifest.json").write_text(json.dumps(m))
    rc, out2 = _run(fx, "record", "--repo", str(fx["repo"]), "--run-dir", str(run_dir),
                    "--writer", str(fx["writer"]))
    assert rc == 2 and out2.get("code") == "hand_mutation_refused", out2
    assert not _lines(fx["writer_log"])


def test_record_reentry_writes_through_the_writer_when_untouched(fx):
    rc, out = _run(fx, *_run_args(fx, "--no-record"))
    assert rc == 0, out
    rc, out2 = _run(fx, "record", "--repo", str(fx["repo"]), "--run-dir", out["run_dir"],
                    "--writer", str(fx["writer"]))
    assert rc == 0, out2
    (w,) = _lines(fx["writer_log"])
    assert w["argv"][w["argv"].index("--run-commit") + 1] == fx["tip"]


def test_refuses_to_record_an_unrestored_target(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "dirty"})
    assert rc == 2 and out.get("code") == "target_not_restored", out
    assert not _lines(fx["writer_log"])


def test_an_engine_run_that_is_not_ok_is_not_recorded(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "notok"})
    assert rc == 1 and out.get("code") == "engine_not_ok", out
    assert out["engine_status"] == "incomplete"
    assert not _lines(fx["writer_log"])


def test_the_frozen_branch_and_its_worktree_are_unchanged(fx):
    # A stub that DOES write to the target (r1 Fable F5): the frozen tree stays clean.
    head_before = _git(["rev-parse", "HEAD"], fx["frozen_wt"])
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "dirty"})
    assert rc == 2 and out.get("code") == "target_not_restored", out
    assert _git(["rev-parse", "HEAD"], fx["frozen_wt"]) == head_before == fx["tip"]
    assert _git(["status", "--porcelain"], fx["frozen_wt"]) == ""
    assert _git(["rev-parse", "refs/heads/frozen"], fx["repo"]) == fx["tip"]


def test_the_trees_it_made_are_removed(fx):
    rc, out = _run(fx, *_run_args(fx))
    assert rc == 0, out
    assert not Path(out["manifest"]["target_tree"]).exists()
    assert not Path(out["manifest"]["engine_tree"]).exists()
    listed = _git(["worktree", "list", "--porcelain"], fx["repo"])
    assert out["manifest"]["target_tree"] not in listed


def test_list_runs_the_engine_with_list_and_records_nothing(fx):
    rc, out = _run(fx, *_run_args(fx, "--list"))
    assert rc == 0, out
    assert out["mutants"] == 7
    (call,) = _lines(fx["stub_log"])
    assert "--list" in call["argv"]
    assert not _lines(fx["writer_log"])


def test_refuses_a_missing_writer(fx):
    rc, out = _run(fx, *_run_args(fx)[:-4], "--writer", str(fx["tmp"] / "nope.py"),
                   "--runs-dir", str(fx["runs"]))
    assert rc == 2 and out.get("code") == "writer_missing", out
    assert not _lines(fx["stub_log"])


def test_refuses_an_unknown_branch(fx):
    args = _run_args(fx)
    args[args.index("frozen")] = "no-such-branch"
    rc, out = _run(fx, *args)
    assert rc == 2 and out.get("code") == "no_such_branch", out


def test_the_engines_lock_file_in_the_backup_dir_is_not_a_stranded_backup(fx):
    # Found on real data 2026-11-28: the engine keeps <tree>.mutation-run.lock in the backup
    # dir by design, and a check counting every file refused both real --list runs.
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "lockfile"})
    assert rc == 0, out
    assert out["manifest"]["stranded_backups"] == []
    assert len(_lines(fx["writer_log"])) == 1


def test_a_stranded_mutation_backup_refuses_the_record(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "stranded"})
    assert rc == 2 and out.get("code") == "target_not_restored", out
    assert [Path(x).name for x in out["stranded_backups"]] == [
        "%2Fsome%2Ftree%2Ftools%2Fmutation_check.py.mutation_backup"]
    assert not _lines(fx["writer_log"])


def test_the_default_runs_dir_keeps_the_backup_dir_outside_the_main_checkout(fx):
    # No --runs-dir: the run dir defaults under the main checkout (here the fixture repo).
    args = _run_args(fx)
    i = args.index("--runs-dir")
    del args[i:i + 2]
    rc, out = _run(fx, *args)
    assert rc == 0, out
    assert Path(out["run_dir"]).resolve().is_relative_to(fx["repo"].resolve())
    (call,) = _lines(fx["stub_log"])
    assert not Path(call["backup"]).resolve().is_relative_to(fx["repo"].resolve())


def test_record_refuses_a_list_run_dir(fx):
    # r1 Grok F2, Fable F1: a --list run.json is status ok with no counts.
    rc, out = _run(fx, *_run_args(fx, "--list"))
    assert rc == 0, out
    rc, out2 = _run(fx, "record", "--repo", str(fx["repo"]), "--run-dir", out["run_dir"],
                    "--writer", str(fx["writer"]))
    assert rc == 2 and out2.get("code") == "list_run_not_recordable", out2
    assert not _lines(fx["writer_log"])


def test_an_inherited_git_dir_does_not_hide_a_branch_target_tree(fx):
    # r1 Grok F3, Fable F6: with GIT_DIR on a detached checkout, git ignored cwd and the
    # frozen branch's own worktree passed the detached check.
    t = _detached(fx, "decoy")
    gitdir = _git(["rev-parse", "--absolute-git-dir"], t)
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(fx["frozen_wt"])),
                   env_extra={"GIT_DIR": gitdir, "GIT_WORK_TREE": str(t)})
    assert rc == 2 and out.get("code") == "target_tree_not_detached", out
    assert not _lines(fx["stub_log"])
    assert _git(["status", "--porcelain"], fx["frozen_wt"]) == ""


def test_a_survivors_run_is_refused_with_its_survivor_list(fx):
    # r1 Grok F1: the writer records status ok only, so a survivors run is not recorded,
    # and the survivors come back so they can be killed or allowlisted before a rerun.
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "survivors"})
    assert rc == 1 and out.get("code") == "engine_not_ok", out
    assert out["engine_status"] == "survivors"
    assert out["survivors"] == [{"line": 2, "op": "Gt->GtE"}]
    assert not _lines(fx["writer_log"])


def test_inherited_mutation_state_is_not_passed_to_the_engine(fx):
    # r1 Fable F7: STRIP_ENV is enforced, not only declared.
    names = ["MUTATION_IN_WORKTREE_CHILD", "MUTATION_TREE_LOCK_HELD", "MUTATION_CHECK_ACTIVE",
             "MUTATION_SWEEP_ACTIVE", "MUTATION_CACHE_DIR"]
    rc, out = _run(fx, *_run_args(fx), env_extra={n: "/x" for n in names})
    assert rc == 0, out
    (call,) = _lines(fx["stub_log"])
    assert call["inherited"] == []


def test_a_tree_git_will_not_remove_is_reported(fx):
    # r1 Fable F3: a failed removal was silent and the run said ok.
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import mutation_self as ms
    d = ms._make_tree(fx["repo"], fx["trees"], fx["tip"])
    _git(["worktree", "lock", str(d)], fx["repo"])
    try:
        assert ms._remove_tree(fx["repo"], d) is False
        assert d.exists()
    finally:
        _git(["worktree", "unlock", str(d)], fx["repo"])
        _git(["worktree", "remove", "--force", str(d)], fx["repo"])


def test_the_engines_real_scrub_keeps_the_private_backup_dir_for_the_tests(fx):
    # ORG 38 ruling on r1 B: the TEST SUBPROCESSES, where the mutant runs, must see the
    # private dir. This runs the engine's own _test_env_base (not the stub) on the env the
    # driver hands the engine, for a linked worktree of the fixture repo.
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import mutation_check as mc
    import mutation_self as ms
    t = _detached(fx, "scrubbed")
    args = _run_args(fx)              # default runs dir: inside the (fixture) main checkout
    i = args.index("--runs-dir")
    del args[i:i + 2]
    rc, out = _run(fx, *args)
    assert rc == 0, out
    private = Path(out["manifest"]["backup_dir"])
    kept = mc._test_env_base(ms._engine_env(t, private), root=t)
    assert kept.get("MUTATION_BACKUP_DIR") == str(private)
    # Control: the same scrub drops a backup dir inside the main checkout, which is where
    # df84a06e put it by default. Without this the assertion above could pass vacuously.
    inside = fx["repo"] / "output" / "analysis" / "mutation-self" / "x" / "backups"
    dropped = mc._test_env_base(ms._engine_env(t, inside), root=t)
    assert "MUTATION_BACKUP_DIR" not in dropped



# ---------------------------------------------------------------- pre-mutation kills (S24)
# Each test below kills a mutant predicted to survive from `mutation_check.py --list` on
# tools/mutation_self.py (1638f178), before the driver's own mutation run.

def _ms():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import mutation_self as ms
    return ms


def _no_record_run(fx, **env):
    rc, out = _run(fx, *_run_args(fx, "--no-record"), env_extra=env or None)
    return rc, out


def _record_again(fx, run_dir, env_extra=None, writer=None):
    return _run(fx, "record", "--repo", str(fx["repo"]), "--run-dir", str(run_dir),
                "--writer", str(writer or fx["writer"]), env_extra=env_extra)


def test_importable_as_a_package_from_the_repo_root():
    # The sibling import of conftest_guard needs tools/ on sys.path; the driver inserts it.
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", "import tools.mutation_self as m; "
                        "print(m.BACKUP_SUFFIX)"], cwd=str(REPO_ROOT), env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ".mutation_backup"


def test_a_refusal_carries_its_message():
    e = _ms().Refusal("x_code", "the message", extra_field=1)
    assert str(e) == "the message" and e.code == "x_code" and e.rc == 2
    assert e.extra == {"extra_field": 1}


def test_refusal_and_error_statuses_and_exit_codes(fx):
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(fx["frozen_wt"])))
    assert rc == 2 and out["status"] == "refused"
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "notok"})
    assert rc == 1 and out["status"] == "error"


def test_the_happy_run_reports_everything_it_did(fx):
    rc, out = _run(fx, *_run_args(fx))
    assert rc == 0, out
    assert "trees_left" not in out
    run_dir = Path(out["run_dir"])
    m = out["manifest"]
    from datetime import datetime
    assert datetime.fromisoformat(m["started"]) <= datetime.fromisoformat(m["ended"])
    assert (run_dir / "engine.stderr").read_text() == "stub-engine-stderr\n"
    rec = json.loads((run_dir / "record.json").read_text())
    assert rec["writer_rc"] == 0 and out["record"]["writer_rc"] == 0
    assert out["counts"] == {"killed": 2, "survived": 0, "allowlisted": 0, "unfinished": 0}
    # The backup dir held only the engine's lock file, so it is removed after the run.
    assert not Path(m["backup_dir"]).exists()
    assert m["target_restored"] is True and m["engine_exit"] == 0


def test_a_stranded_backup_dir_is_kept_for_diagnosis(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "stranded"})
    assert rc == 2 and out["code"] == "target_not_restored"
    assert Path(out["stranded_backups"][0]).exists()


def test_a_missing_trees_dir_is_created(fx):
    rc, out = _run(fx, *_run_args(fx),
                   env_extra={"MUTATION_SELF_TREES_DIR": str(fx["trees"] / "new" / "deeper")})
    assert rc == 0, out
    assert (fx["trees"] / "new" / "deeper").is_dir()


def test_no_record_needs_no_writer(fx):
    args = _run_args(fx, "--no-record")
    args[args.index("--writer") + 1] = str(fx["tmp"] / "absent-writer.py")
    rc, out = _run(fx, *args)
    assert rc == 0, out
    assert "writer_sha256" not in out["manifest"]


def test_refuses_a_target_tree_that_does_not_exist(fx):
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(fx["tmp"] / "nowhere")))
    assert rc == 2 and out["code"] == "target_tree_missing", out


def test_refuses_a_target_tree_at_another_commit(fx):
    d = fx["tmp"] / "at-base"
    _git(["worktree", "add", "-q", "--detach", str(d), fx["base"]], fx["repo"])
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(d)))
    assert rc == 2 and out["code"] == "target_tree_wrong_commit", out
    assert not _lines(fx["stub_log"])


def test_refuses_a_dirty_target_tree(fx):
    t = _detached(fx, "dirty")
    (t / "tests" / "scripts" / "test_x.py").write_text("def test_x():\n    assert 1\n")
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(t)))
    assert rc == 2 and out["code"] == "target_tree_dirty", out
    assert not _lines(fx["stub_log"])


def test_a_failing_checked_git_call_is_refused(fx):
    plain = fx["tmp"] / "plain"
    plain.mkdir()
    rc, out = _run(fx, *_run_args(fx, "--target-tree", str(plain)),
                   env_extra={"GIT_CEILING_DIRECTORIES": str(fx["tmp"])})
    assert rc == 2 and out["code"] == "git_failed", out


def test_an_engine_ref_without_the_engine_is_refused(fx):
    rc, out = _run(fx, *_run_args(fx, "--engine-ref", "no-such-ref-anywhere"))
    assert rc == 2 and out["code"] == "no_such_blob", out


def test_record_refuses_a_run_json_that_is_not_an_object(fx):
    rc, out = _no_record_run(fx)
    run_dir = Path(out["run_dir"])
    (run_dir / "run.json").write_text("[1, 2]")
    m = json.loads((run_dir / "manifest.json").read_text())
    m["run_json_sha256"] = hashlib.sha256(b"[1, 2]").hexdigest()
    (run_dir / "manifest.json").write_text(json.dumps(m))
    rc, out2 = _record_again(fx, run_dir)
    assert rc == 1 and out2["code"] == "engine_output_unparsed", out2


def test_record_refuses_a_run_that_was_not_ok(fx):
    rc, out = _run(fx, *_run_args(fx, "--no-record"), env_extra={"STUB_MODE": "notok"})
    assert rc == 1
    rc, out2 = _record_again(fx, out["run_dir"])
    assert rc == 1 and out2["code"] == "engine_not_ok", out2
    assert not _lines(fx["writer_log"])


def test_record_refuses_a_run_whose_target_was_not_restored(fx):
    rc, out = _run(fx, *_run_args(fx, "--no-record"), env_extra={"STUB_MODE": "dirty"})
    assert rc == 2 and out["code"] == "target_not_restored"
    rc, out2 = _record_again(fx, out["run_dir"])
    assert rc == 2 and out2["code"] == "target_not_restored", out2
    assert not _lines(fx["writer_log"])


def test_record_refuses_a_missing_writer(fx):
    rc, out = _no_record_run(fx)
    rc, out2 = _record_again(fx, out["run_dir"], writer=fx["tmp"] / "gone.py")
    assert rc == 2 and out2["code"] == "writer_missing", out2


def test_record_refuses_when_the_branch_moved(fx):
    rc, out = _no_record_run(fx)
    (fx["frozen_wt"] / "tests" / "scripts" / "test_x.py").write_text(
        "def test_x():\n    assert True\n# moved\n")
    _git(["commit", "-qam", "move"], fx["frozen_wt"])
    rc, out2 = _record_again(fx, out["run_dir"])
    assert rc == 2 and out2["code"] == "branch_moved", out2
    assert not _lines(fx["writer_log"])


def test_record_reports_a_writer_refusal(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"WRITER_MODE": "refuse"})
    assert rc == 2 and out["code"] == "writer_refused", out
    assert out["writer_output"]["message"] == "stub refusal"
    rec = json.loads((Path(fx["runs"]).glob("*/record.json").__next__()).read_text())
    assert rec["writer_rc"] == 2


def test_record_reentry_removes_the_tree_it_made(fx):
    rc, out = _no_record_run(fx)
    rc, out2 = _record_again(fx, out["run_dir"])
    assert rc == 0, out2
    (w,) = _lines(fx["writer_log"])
    wt = Path(w["argv"][w["argv"].index("--worktree") + 1])
    assert wt.parent.resolve() == fx["trees"].resolve() and not wt.exists()
    assert out2["record"]["writer_rc"] == 0


def test_remove_tree_leaves_a_tree_it_did_not_make(fx):
    ms = _ms()
    t = _detached(fx, "not-ours")
    assert ms._remove_tree(fx["repo"], t) is True
    assert t.exists()


def test_a_tree_git_will_not_remove_is_reported_on_stderr(fx, capsys):
    ms = _ms()
    d = ms._make_tree(fx["repo"], fx["trees"], fx["tip"])
    _git(["worktree", "lock", str(d)], fx["repo"])
    try:
        assert ms._remove_tree(fx["repo"], d) is False
        assert f"could not remove {d}" in capsys.readouterr().err
    finally:
        _git(["worktree", "unlock", str(d)], fx["repo"])
        _git(["worktree", "remove", "--force", str(d)], fx["repo"])


def test_trees_left_reaches_the_output_of_a_run(fx, monkeypatch, capsys):
    ms = _ms()
    for k, v in {"MUTATION_SELF_TREES_DIR": str(fx["trees"]), "STUB_LOG": str(fx["stub_log"]),
                 "WRITER_LOG": str(fx["writer_log"])}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(ms, "_remove_tree", lambda repo, d: False)
    try:
        rc = ms.main(_run_args(fx))
        out = json.loads(capsys.readouterr().out)
    finally:
        for line in _git(["worktree", "list", "--porcelain"], fx["repo"]).splitlines():
            if line.startswith("worktree ") and "/trees/selfmut-" in line:
                _git(["worktree", "remove", "--force", line.split(" ", 1)[1]], fx["repo"])
    assert rc == 0
    assert len(out["trees_left"]) == 2


def test_the_default_runs_dir_is_the_main_checkouts_from_a_linked_worktree(fx):
    # The default runs dir comes from vault_paths.main_checkout, the repo's one resolver
    # (test_main_checkout_single_source.py). From the main checkout and from a linked
    # worktree it is the same path: <main checkout>/output/analysis/mutation-self.
    want = (fx["repo"] / "output" / "analysis" / "mutation-self").resolve()
    # A subdirectory too (the default --repo '.' started below the root): main_checkout does
    # not walk upward, so the driver resolves --show-toplevel first (last-round 9.F1 / 10.F1:
    # a nested output/ is not covered by .gitignore's /output/).
    for repo in (fx["repo"], fx["repo"] / "tools", fx["frozen_wt"], fx["frozen_wt"] / "tools"):
        args = _run_args(fx)
        i = args.index("--runs-dir")
        del args[i:i + 2]
        args[args.index("--repo") + 1] = str(repo)
        rc, out = _run(fx, *args)
        assert rc == 0, out
        assert Path(out["run_dir"]).resolve().parent == want, (repo, out["run_dir"])


@pytest.mark.parametrize("flags,sent", [
    ([], []), (["--timeout", "900"], ["--timeout", "900"]),
    (["--accept-estimate"], ["--accept-estimate"]),
], ids=["neither", "timeout", "accept-estimate"])
def test_the_engine_options_are_passed_through_only_when_given(fx, flags, sent):
    _run(fx, *_run_args(fx, *flags))
    (e,) = _lines(fx["stub_log"])
    got = [x for i, x in enumerate(e["argv"]) if x in ("--timeout", "--accept-estimate")
           or e["argv"][i - 1] == "--timeout"]
    assert got == sent


def test_the_engines_progress_is_shown_while_it_runs(fx):
    """The stub waits, after its progress line, for a file this test writes only once it has
    read that line: a driver that prints at the end never shows it in time."""
    seen = fx["tmp"] / "seen"
    env = {k: v for k, v in os.environ.items() if not k.startswith("MUTATION_")}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_SELF_TREES_DIR=str(fx["trees"]),
               STUB_LOG=str(fx["stub_log"]), WRITER_LOG=str(fx["writer_log"]),
               STUB_WAIT_FOR=str(seen))
    with subprocess.Popen([sys.executable, str(TOOL), *_run_args(fx)], cwd=str(fx["repo"]),
                          env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        first = p.stderr.readline()
        on_disk = [f.read_text() for f in fx["runs"].rglob("engine.stderr")]
        seen.write_text("x")
        out = json.loads(p.stdout.read())
    assert first == "stub-engine-stderr\n"
    assert on_disk == [first], "the saved copy lags behind what was shown"
    assert out["status"] == "ok", out
    assert (Path(out["run_dir"]) / "engine.stderr").read_text() == "stub-engine-stderr\n"


def test_the_default_writer_is_the_main_checkouts_own(fx):
    """Asked from a linked worktree, and it carries what the run handed over: the default
    once named an old worktree whose writer dropped the isolation result."""
    main_writer = fx["repo"] / "tools" / "design_checklist.py"
    main_writer.write_text(STUB_WRITER)
    args = _run_args(fx)
    at = args.index("--writer")
    del args[at:at + 2]
    args[args.index("--repo") + 1] = str(fx["frozen_wt"])
    rc, out = _run(fx, *args)
    assert rc == 0 and out["record"]["writer"] == str(main_writer), out
    (w,) = _lines(fx["writer_log"])
    assert w["argv"][0] == "mutation-record"
    rc, out = _run(fx, "record", "--run-dir", out["run_dir"], "--repo", str(fx["repo"]))
    assert rc == 0 and out["record"]["writer"] == str(main_writer), out


def test_a_refused_engine_run_says_why(fx):
    rc, out = _run(fx, *_run_args(fx), env_extra={"STUB_MODE": "refused"})
    assert rc == 1 and out["engine_code"] == "run_projected_past_max_hours", out
    assert out["engine_message"] == "too long"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("closes_stderr", [False, True],
                         ids=["while it reads progress", "after stderr has ended"])
def test_an_interrupted_driver_leaves_no_engine_running(tmp_path, closes_stderr):
    """The engine names itself in a file and then sleeps for two minutes; only the driver
    gets the interrupt."""
    named = tmp_path / "pid"
    engine = (f"import os, time\nif {closes_stderr}: os.close(2)\n"
              f"open({str(named)!r} + '.new', 'w').write(str(os.getpid()))\n"
              f"os.rename({str(named)!r} + '.new', {str(named)!r})\ntime.sleep(120)\n")
    driver = (f"import os, signal, sys; sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})\n"
              "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
              "from pathlib import Path\nimport mutation_self as ms\n"
              f"d = Path({str(tmp_path)!r})\n"
              f"ms._run_engine([sys.executable, '-c', {engine!r}], d, dict(os.environ), d)\n")
    pid = None
    with subprocess.Popen([sys.executable, "-c", driver], stderr=subprocess.PIPE,
                          text=True) as p:
        try:
            end = time.time() + 60
            while not named.exists() and p.poll() is None and time.time() < end:
                time.sleep(0.02)
            pid = int(named.read_text())
            p.send_signal(signal.SIGINT)
            err = p.communicate(timeout=60)[1]
            end = time.time() + 20
            while _alive(pid) and time.time() < end:
                time.sleep(0.02)
            assert not _alive(pid), "the engine outlived its driver"
            assert p.returncode != 0 and "KeyboardInterrupt" in err, err
        finally:
            p.kill()
            if pid is not None and _alive(pid):
                os.kill(pid, signal.SIGKILL)
