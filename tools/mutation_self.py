#!/usr/bin/env python3
"""mutation_self.py -- a tool-made mutation record for tools/mutation_check.py itself.

    run    --branch B --base REF --tests T [T ...] [--list] [--no-record] [--max-hours H]
           [--timeout S] [--accept-estimate] [--engine PATH] [--engine-ref REF]
           [--target-tree DIR] [--writer PATH] [--runs-dir DIR] [--repo DIR]
    record --run-dir D [--writer PATH] [--repo DIR]

WHY. mutation_check.py refuses to mutate the file it runs from (code self_mutation_refused,
`target.resolve() == SELF`): a mutant that breaks its restore logic corrupted two unrelated
files on 2026-08-19. Under --in-worktree the child runs the worktree's copy, which is the
target again, so that flag does not lift the refusal. The owner's rule (2026-11-28, org 67):
"I never want to hand-do hand mutation. I want to make sure that it goes through specific
scripts." This driver is that script. It changes nothing in mutation_check.py.

HOW. Two detached checkouts of the branch tip, under MUTATION_SELF_TREES_DIR (default
~/Library/Caches/claude-worktrees/):
  engine/  holds the PINNED engine: its tools/mutation_check.py, checked byte-for-byte
           against the blob at --engine-ref (default: the tip) before the run.
  target/  the tree the engine mutates: cwd and MUTATION_REPO_ROOT point here.
SELF is engine/tools/mutation_check.py, the target is target/tools/mutation_check.py, so
the engine's own refusal never fires and the restore logic that runs is the unmutated copy.
MUTATION_BACKUP_DIR is a private directory under the trees dir, so a mutant that breaks
backup paths in the target's code cannot touch the shared store other runs use. It must
sit OUTSIDE the main checkout: the engine's _test_env_base drops, by value, every variable
pointing into it, and the test subprocesses (where the mutant runs) would then fall back
to the shared store (r1 Grok F4, Fable F2). It is removed after the run unless a
*.mutation_backup was stranded there. Every git call drops GIT_*.
The branch's own worktree is never touched: a --target-tree that is checked out on a branch
is refused.

RECORD. The engine's stdout is kept verbatim as run.json, and manifest.json records the
hashes (engine, target before and after, run.json, writer). Recording refuses a run.json
whose sha256 no longer matches the manifest (hand-edited), any `kind: hand-mutation` JSON,
an engine status other than ok (a survivors run comes back with its survivor list), a
--list run directory, and a target that is not back to the tip's blob. Then it
calls the record writer (S1's design_checklist.py mutation-record) with --worktree set to a
detached checkout at the tip: that writer requires HEAD == refs/heads/<branch>, which a
detached checkout at the same commit meets.
LIMIT: the manifest is a plain file. Someone who edits run.json AND recomputes the manifest
hash gets past the hash check; the writer's own checks (counts against survivors, target
matched HEAD, run newer than the last commit) still apply. This stops accidental and naive
edits, not a determined forger.

EXIT: 0 ok; 1 the engine ran but its result is not recordable (engine_not_ok,
engine_output_unparsed); 2 refused before or instead of recording. Output is one JSON object.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

# Imported, never re-declared: the suffix conftest_guard.stranded_backups matches on. The
# engine also keeps its flock file (<tree>.mutation-run.lock) in the backup dir by design,
# so "any file there" is not a stranded backup (found on real data, 2026-11-28).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from conftest_guard import SUFFIX as BACKUP_SUFFIX  # noqa: E402
from vault_paths import main_checkout  # noqa: E402  (the one main-checkout resolver)

TARGET_REL = "tools/mutation_check.py"
WRITER_REL = "tools/design_checklist.py"
TREES_ENV = "MUTATION_SELF_TREES_DIR"
MARKER = ".mutation_self_tree"
# Inherited, these would point the pinned engine at another tree or another run's state.
STRIP_ENV = ("MUTATION_REPO_ROOT", "MUTATION_BACKUP_DIR", "MUTATION_IN_WORKTREE_CHILD",
             "MUTATION_TREE_LOCK_HELD", "MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE",
             "MUTATION_CACHE_DIR")


class Refusal(Exception):
    def __init__(self, code: str, message: str, rc: int = 2, **extra):
        super().__init__(message)
        self.code, self.message, self.rc, self.extra = code, message, rc, extra


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _no_git_env() -> dict:
    """os.environ without GIT_*. An inherited GIT_DIR makes git ignore cwd and answer for
    another checkout; the engine strips them for the same reason (r1 Grok F3, Fable F6)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(args: list, cwd, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                       env=_no_git_env())
    if check and r.returncode != 0:
        raise Refusal("git_failed", f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip() if r.returncode == 0 else ""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _blob(repo: Path, ref: str, rel: str) -> bytes:
    r = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=str(repo), capture_output=True,
                       env=_no_git_env())
    if r.returncode != 0:
        raise Refusal("no_such_blob", f"{rel} does not exist at {ref}")
    return r.stdout


def _tip(repo: Path, branch: str) -> str:
    tip = _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], repo, check=False)
    if not tip:
        raise Refusal("no_such_branch", f"no local branch {branch!r}")
    return tip


def _toplevel(repo) -> Path:
    """The root of the checkout holding `repo`. vault_paths.main_checkout does not walk
    upward, so a --repo below the root (the default '.' started from a subdirectory) would
    place the run dir at <subdir>/output/, which .gitignore's /output/ does not cover
    (last-round 9.F1 / 10.F1, 2026-11-29)."""
    top = _git(["rev-parse", "--show-toplevel"], repo)
    return Path(top).resolve()


def _writer(arg: str | None, repo: Path) -> Path:
    """--writer, or the main checkout's own record writer. The default used to name one old
    worktree, whose copy drops the isolation result, so landing refused the record (S6,
    2026-12-22)."""
    return Path(arg) if arg else Path(main_checkout(repo)) / WRITER_REL


def _run_engine(argv: list, cwd: Path, env: dict, run_dir: Path) -> tuple[int, bytes]:
    """(exit code, stdout). stderr goes to engine.stderr and to our own stderr line by line,
    so the engine's progress is visible while it runs. stdout goes straight to run.json: a
    second pipe nobody reads until the end could fill and block the engine."""
    out = run_dir / "run.json"
    with open(out, "wb") as so, open(run_dir / "engine.stderr", "wb") as log, \
            subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=so,
                             stderr=subprocess.PIPE) as p:
        try:
            for line in p.stderr:
                log.write(line)
                log.flush()
                print(line.decode("utf-8", "replace"), end="", file=sys.stderr, flush=True)
            p.wait()
        except BaseException:
            p.kill()        # as subprocess.run did
            raise
    return p.returncode, out.read_bytes()


def _inside(a: Path, b: Path) -> bool:
    """True when a is b or lies under it."""
    a, b = a.resolve(), b.resolve()
    return a == b or b in a.parents


def check_separation(engine: Path, target_tree: Path) -> None:
    """Refuse (self_target) any layout where the engine could be the file it mutates.

    One check covers the same-file case too: the target is target_tree / TARGET_REL, so an
    engine that IS the target lies inside the target tree. A separate equality check could
    never fire first (it survived mutation, 2026-11-28, and was deleted per ORG 38)."""
    if _inside(engine, target_tree):
        raise Refusal("self_target", f"the engine {engine} lies inside the target tree "
                                     f"{target_tree}, which the run mutates")


def _make_tree(repo: Path, parent: Path, tip: str) -> Path:
    d = parent / f"selfmut-{uuid.uuid4().hex[:10]}"
    _git(["worktree", "add", "--detach", str(d), tip], repo)
    # Untracked marker, outside the index: teardown removes only trees carrying it.
    (Path(_git(["rev-parse", "--absolute-git-dir"], d)) / MARKER).write_text(tip + "\n")
    return d


def _remove_tree(repo: Path, d: Path) -> bool:
    """Remove a tree this driver made. True when it is gone or was never ours to remove;
    False when git refused (a locked worktree, r1 Fable F3), reported, never silent."""
    gitdir = Path(_git(["rev-parse", "--absolute-git-dir"], d, check=False) or "/nonexistent")
    if not (gitdir / MARKER).exists():
        return True
    _git(["worktree", "remove", "--force", str(d)], repo, check=False)
    if d.exists():
        print(f"mutation_self: could not remove {d}; remove it with "
              f"`git worktree remove --force --force {d}`", file=sys.stderr)
        return False
    return True


def _check_target_tree(d: Path, tip: str) -> None:
    if not d.is_dir():
        raise Refusal("target_tree_missing", f"{d} is not a directory")
    if _git(["symbolic-ref", "-q", "HEAD"], d, check=False):
        raise Refusal("target_tree_not_detached",
                      f"{d} is checked out on a branch; the run mutates its tree, so it must "
                      f"be a detached checkout, never a branch's own worktree")
    if _git(["rev-parse", "HEAD"], d) != tip:
        raise Refusal("target_tree_wrong_commit", f"{d} is not at the tip {tip[:8]}")
    if _git(["status", "--porcelain", "--untracked-files=no"], d):
        raise Refusal("target_tree_dirty", f"{d} has uncommitted changes")


def _engine_env(target_tree: Path, backup: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    env.update({"MUTATION_REPO_ROOT": str(target_tree), "MUTATION_BACKUP_DIR": str(backup),
                "PYTHONIOENCODING": "utf-8"})
    return env


def _refuse_not_ok(d: dict, **extra) -> None:
    """Only status ok is recordable; the writer refuses every other status too. A survivors
    run comes back with its survivor list, to be killed or allowlisted before a rerun."""
    if d.get("status") != "ok":
        raise Refusal("engine_not_ok", f"engine status {d.get('status')!r}, not 'ok'", rc=1,
                      engine_status=d.get("status"), engine_code=d.get("code"),
                      engine_message=d.get("message"),
                      survivors=d.get("survivors"), **extra)


def _record(repo: Path, run_dir: Path, writer: Path, worktree: Path | None) -> dict:
    """Validate run_dir against its manifest, then hand run.json to the writer."""
    mpath, rpath = run_dir / "manifest.json", run_dir / "run.json"
    try:
        m = json.loads(mpath.read_text())
        raw = rpath.read_bytes()
    except (OSError, json.JSONDecodeError) as e:
        raise Refusal("run_dir_unreadable", f"{run_dir}: {e}")
    if _sha(raw) != m.get("run_json_sha256"):
        raise Refusal("run_json_modified", f"{rpath} changed after the run (sha256 differs "
                                           f"from the manifest); a hand-edited result is "
                                           f"never recorded")
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        raise Refusal("engine_output_unparsed", f"{rpath} is not JSON", rc=1)
    if not isinstance(d, dict):
        raise Refusal("engine_output_unparsed", f"{rpath} is not a JSON object", rc=1)
    if d.get("kind") == "hand-mutation":
        raise Refusal("hand_mutation_refused", "a hand-mutation JSON is never recorded "
                                               "through this script")
    if m.get("list") or "--list" in (m.get("argv") or []):
        raise Refusal("list_run_not_recordable", "a --list run enumerates mutants and "
                                                 "measures none; it is never a record")
    _refuse_not_ok(d)
    if not m.get("target_restored"):
        raise Refusal("target_not_restored", "the target was not back to the tip's blob "
                                             "after the run")
    if not writer.is_file():
        raise Refusal("writer_missing", f"no record writer at {writer}")
    tip, branch = m["tip"], m["branch"]
    if _tip(repo, branch) != tip:
        raise Refusal("branch_moved", f"{branch} is no longer at {tip[:8]}; rerun")
    made = None
    if worktree is None:
        made = worktree = _make_tree(repo, Path(m["trees_dir"]), tip)
    try:
        argv = [sys.executable, str(writer), "mutation-record", "--branch", branch,
                "--from", str(rpath), "--worktree", str(worktree), "--run-commit", tip]
        r = subprocess.run(argv, capture_output=True, text=True, cwd=str(worktree),
                           env={**_no_git_env(), "PYTHONIOENCODING": "utf-8"})
    finally:
        if made is not None:
            _remove_tree(repo, made)
    try:
        wout = json.loads(r.stdout)
    except json.JSONDecodeError:
        wout = {"raw": r.stdout[-2000:]}
    rec = {"writer": str(writer), "writer_sha256": _sha(writer.read_bytes()),
           "writer_rc": r.returncode, "writer_output": wout, "at": _now()}
    (run_dir / "record.json").write_text(json.dumps(rec, indent=2))
    if r.returncode != 0:
        raise Refusal("writer_refused", "the record writer refused the run", rc=2,
                      writer_output=wout, writer_stderr=r.stderr[-2000:])
    return rec


def cmd_run(a) -> dict:
    repo = _toplevel(a.repo)
    writer = _writer(a.writer, repo)
    tip = _tip(repo, a.branch)
    target_blob = _blob(repo, tip, TARGET_REL)
    engine_ref = a.engine_ref or tip
    pinned = _blob(repo, engine_ref, TARGET_REL)
    if not a.list and not a.no_record and not writer.is_file():
        raise Refusal("writer_missing", f"no record writer at {writer}")
    # Not created here: `git worktree add` creates missing parents, and the backup dir's
    # mkdir(parents=True) creates it before the engine starts (a trees.mkdir survived
    # mutation as dead code, 2026-11-28, deleted per ORG 38).
    trees = Path(os.environ.get(TREES_ENV) or
                 Path.home() / "Library" / "Caches" / "claude-worktrees").resolve()
    runs = Path(a.runs_dir) if a.runs_dir else \
        Path(main_checkout(repo)) / "output" / "analysis" / "mutation-self"
    made: list = []
    out: dict = {}
    try:
        if a.target_tree:
            target_tree = Path(a.target_tree).resolve()
            _check_target_tree(target_tree, tip)
        else:
            target_tree = _make_tree(repo, trees, tip)
            made.append(target_tree)
        engine_tree = None
        if a.engine:
            engine = Path(a.engine).resolve()
        else:
            engine_tree = _make_tree(repo, trees, engine_ref)
            made.append(engine_tree)
            engine = engine_tree / TARGET_REL
        target = target_tree / TARGET_REL
        check_separation(engine, target_tree)
        engine_bytes = engine.read_bytes() if engine.is_file() else b""
        if _sha(engine_bytes) != _sha(pinned):
            raise Refusal("engine_not_pinned", f"{engine} is not byte-identical to "
                                               f"{engine_ref[:12]}:{TARGET_REL}")
        # No pre-run "target equals the tip's blob" check: a fresh detached checkout holds
        # that blob, a --target-tree passed _check_target_tree's status check, and a filter
        # that changed the bytes fails target_restored after the run (the check survived
        # mutation as dead code, 2026-11-28, deleted per ORG 38).

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        run_dir = runs / f"{a.branch.replace('/', '__')}-{tip[:8]}-{stamp}-{uuid.uuid4().hex[:6]}"
        run_dir.mkdir(parents=True)
        # NOT under the run dir: that defaults into the main checkout, and the engine's
        # _test_env_base drops, by value, every variable pointing there, so the test
        # subprocesses (where the mutant runs) fell back to the shared store (r1 Grok F4,
        # Fable F2). The trees dir is outside the main checkout.
        backup = trees / f"{run_dir.name}-backups"
        backup.mkdir(parents=True)
        # --isolation: landing refuses a mutation record with no isolation result (C3,
        # 120426 ready-by-morning design 8a), so the self-record runs each test file alone.
        argv = [sys.executable, str(engine), TARGET_REL, "--changed-lines-only",
                "--base", a.base, "--json", "--isolation", "--max-hours", str(a.max_hours)]
        if a.timeout is not None:
            argv += ["--timeout", str(a.timeout)]
        if a.accept_estimate:
            argv.append("--accept-estimate")
        if a.list:
            argv.append("--list")
        argv += ["--tests", *a.tests]
        m = {"schema": 1, "branch": a.branch, "tip": tip, "base": a.base,
             "target": TARGET_REL, "tests": list(a.tests), "list": bool(a.list),
             "engine_ref": engine_ref, "engine_path": str(engine),
             "engine_tree": str(engine_tree) if engine_tree else None,
             "engine_sha256": _sha(engine_bytes), "target_tree": str(target_tree),
             "target_sha256_before": _sha(target_blob), "trees_dir": str(trees),
             "backup_dir": str(backup), "argv": argv[1:], "started": _now()}
        # The target tree is detached, so the engine cannot name the branch in its result row.
        env = {**_engine_env(target_tree, backup), "MUTATION_RESULT_BRANCH": a.branch}
        engine_exit, stdout = _run_engine(argv, target_tree, env, run_dir)
        after = (target_tree / TARGET_REL).read_bytes() if target.is_file() else b""
        stranded = sorted(str(p) for p in [*backup.rglob("*" + BACKUP_SUFFIX),
                                            *target_tree.rglob("*" + BACKUP_SUFFIX)])
        m.update({"ended": _now(), "engine_exit": engine_exit,
                  "run_json_sha256": _sha(stdout), "target_sha256_after": _sha(after),
                  "target_restored": after == target_blob and not stranded,
                  "stranded_backups": stranded})
        if not stranded:
            shutil.rmtree(backup, ignore_errors=True)   # only the engine's lock file is left
        if writer.is_file():
            m.update({"writer": str(writer), "writer_sha256": _sha(writer.read_bytes())})
        (run_dir / "manifest.json").write_text(json.dumps(m, indent=2))
        out = {"status": "ok", "run_dir": str(run_dir), "manifest": m}
        try:
            d = json.loads(stdout)
        except json.JSONDecodeError:
            raise Refusal("engine_output_unparsed", "the engine's stdout is not one JSON "
                                                    "object; see run.json", rc=1,
                          run_dir=str(run_dir))
        if not m["target_restored"]:
            raise Refusal("target_not_restored", "the target was not back to the tip's blob "
                          "after the run, or a backup was left", run_dir=str(run_dir),
                          stranded_backups=stranded)
        if a.list:
            out.update({"mutants": d.get("mutants"), "engine_status": d.get("status")})
            return out
        _refuse_not_ok(d, run_dir=str(run_dir))
        out["counts"] = {k: d.get(k) for k in ("killed", "survived", "allowlisted",
                                               "unfinished")}
        if not a.no_record:
            out["record"] = _record(repo, run_dir, writer, target_tree)
        return out
    finally:
        # `out` is the object already returned, so a tree left behind reaches the caller.
        left = [str(tree) for tree in made if not _remove_tree(repo, tree)]
        if left:
            out["trees_left"] = left


def cmd_record(a) -> dict:
    repo = _toplevel(a.repo)
    rec = _record(repo, Path(a.run_dir).resolve(), _writer(a.writer, repo), None)
    return {"status": "ok", "run_dir": str(Path(a.run_dir).resolve()), "record": rec}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the pinned engine against the tip and record it")
    r.add_argument("--branch", required=True)
    r.add_argument("--base", required=True, help="--changed-lines-only base for the engine")
    r.add_argument("--tests", nargs="+", required=True)
    r.add_argument("--max-hours", type=float, default=2.0)
    r.add_argument("--timeout", type=int, default=None,
                   help="passed to the engine (default: the engine's own)")
    r.add_argument("--accept-estimate", action="store_true",
                   help="passed to the engine: start a run estimated past --max-hours")
    r.add_argument("--list", action="store_true", help="enumerate mutants, run nothing")
    r.add_argument("--no-record", action="store_true", help="run, but do not call the writer")
    r.add_argument("--engine", default=None,
                   help="a pinned engine file outside the target tree (default: a fresh "
                        "detached checkout's copy)")
    r.add_argument("--engine-ref", default=None,
                   help="the commit whose tools/mutation_check.py the engine must equal "
                        "(default: the tip)")
    r.add_argument("--target-tree", default=None,
                   help="an existing DETACHED checkout at the tip (default: a fresh one)")
    r.add_argument("--writer", default=None,
                   help="default: <main checkout>/tools/design_checklist.py")
    r.add_argument("--runs-dir", default=None,
                   help="default: <main checkout>/output/analysis/mutation-self")
    r.add_argument("--repo", default=".")
    rc = sub.add_parser("record", help="record a run directory made by `run --no-record`")
    rc.add_argument("--run-dir", required=True)
    rc.add_argument("--writer", default=None,
                   help="default: <main checkout>/tools/design_checklist.py")
    rc.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    try:
        out = cmd_run(a) if a.cmd == "run" else cmd_record(a)
    except Refusal as e:
        print(json.dumps({"status": "refused" if e.rc == 2 else "error", "code": e.code,
                          "message": e.message, **e.extra}))
        return e.rc
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
