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
import subprocess
import sys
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
                            "backup": os.environ.get("MUTATION_BACKUP_DIR")}) + "\n")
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
    assert call["backup"] and Path(call["backup"]).resolve().is_relative_to(
        Path(out["run_dir"]).resolve())
    assert call["argv"][0] == "tools/mutation_check.py"
    assert "--changed-lines-only" in call["argv"] and fx["base"] in call["argv"]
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
    head_before = _git(["rev-parse", "HEAD"], fx["frozen_wt"])
    rc, out = _run(fx, *_run_args(fx))
    assert rc == 0, out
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
