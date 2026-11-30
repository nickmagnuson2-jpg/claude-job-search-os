#!/usr/bin/env python3
"""mutation_sweep.py — measure mutation survival across every auditable tool.

WHY THIS EXISTS. `mutation_check.py` answers "is THIS tool's suite real?" one file at a
time. Nobody had ever asked it of the whole corpus, so the repo carried a 2,840-test suite
and no idea what fraction of its decisions any test observes. The first 7 tools measured
on 2026-08-26 returned 518 survivors of 1,356 mutants -- 38% of mutated decisions changed
behaviour with the suite still green, and one tool (`gmail_fetch.py`) survived 282 of 377.
A green suite is not evidence; this produces the count that is.

SELECTION IS DETERMINISTIC, not a judgment call: every `tools/*.py` that has a matching
`tests/scripts/test_<name>.py` and no entry in `tools/mutation-allow.json`.

THREE FILES ARE EXCLUDED, for the same reason at different layers. `mutation_check.py`
refuses itself (a tool that rewrites live source must never rewrite itself). This file
excludes itself here, because the sweep executes FROM it: making it a target means
rewriting live source under the running process. Both are RECORDED as `mutants: -1` (SELF_EXCLUDED; an engine failure is -2) rather
than dropped, so `self_excluded` names them and the selected-vs-auditable accounting still
adds up. Neither is unmeasurable -- run `mutation_check.py` on either one directly, with no
sweep in flight. Both have test files as of 2026-08-26.

The third is `job_quiesce.py`, added 2026-09-01: it is the runner's own restore path for
the launchd jobs the sweep takes down, and a SIGKILL mid-mutation would leave the NEXT run
importing a mutated restorer at startup. Same remedy -- measure it directly, not in a
sweep.

SERIAL ON PURPOSE. `mutation_check` rewrites its target in place, so two concurrent runs in
one tree corrupt each other -- agents hit `isolation_failed` purely from a sibling's
stranded backup, and every suite-green claim in that run became worthless. Do NOT
"parallelise" by backgrounding several copies: that recreates the exact bug this works
around. If parallelism is wanted, it is one git worktree per runner, not one tree.

RESUMABLE. Completed tools are read back from the state file and skipped, so a kill, crash,
or reboot costs at most the single tool in flight. A tool is completed only while its
source is what was measured: each row records a hash of the file (`src`), and a tool whose
file has changed since is measured again.

WHILE IT RUNS THE TREE IS UNSAFE FOR ORDINARY WORK. At any instant one `tools/*.py` is
mutated on disk. `tests/conftest.py` refuses to run at all (exit 3) while a
`.mutation_backup` exists, which is the loud half. The silent half is skills: `/remember`,
`/pipe`, `/act` and friends shell out to `tools/*.py` and would execute the mutant against
real data files. See docs/mutation-baseline-runbook.md.

USAGE
    PYTHONIOENCODING=utf-8 python3 tools/mutation_sweep.py --targets      # build the list
    PYTHONIOENCODING=utf-8 python3 tools/mutation_sweep.py                # run / resume
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

# ONE source of truth for "which tests cover this tool". Restating the rule here is what
# let selection and measurement drift apart.
#
# The path insert is load-bearing, not defensive boilerplate: `python3 tools/mutation_sweep.py`
# puts tools/ on sys.path[0], but importing this file BY PATH (spec_from_file_location, which
# is how its own tests load it) does not, and the bare import then dies with
# ModuleNotFoundError. Same file, two import mechanisms, and only one of them worked.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mutation_check  # noqa: E402
import job_quiesce  # noqa: E402

REPO_ROOT = Path(os.environ.get("MUTATION_REPO_ROOT",
                                Path(__file__).resolve().parents[1])).resolve()
import mutation_state  # noqa: E402
DEFAULT_STATE = mutation_state.state_dir()
# pipe_write.py needs 68 minutes and was lost at the old 45-minute cap, taking the rest
# of the run's isolation results with it.
#
# Raised 120 -> 300 on 2026-08-28. Cost is mutants x mapped test files, and todo_write.py
# is 541 x 15 = 8115 test-runs. Calibrated against pipe_write's measured 68 minutes for
# 2431 runs (~1.7s/run), that is ~227 minutes, so at 120 it could never finish: it burned
# two hours and returned UNAUDITED_TIMEOUT, which is no information at all. The cap exists
# to stop one tool eating a whole night, not to be shorter than the corpus's largest tool.
TOOL_TIMEOUT = 300 * 60

# The sweep executes FROM this file. Letting it become a target means rewriting live
# source out from under the running process -- the same hazard mutation_check.py refuses
# itself for. Matched by NAME, not by resolved path, because REPO_ROOT is overridable.
SELF_NAME = Path(__file__).name

# Modules the RUNNER depends on, which therefore must not be rewritten as targets.
# job_quiesce.py is the restore path for the launchd jobs this sweep takes down. The
# parent holds it in sys.modules for the whole run, so mutating it on disk is harmless
# while the run is alive -- the hazard is the NEXT run. A SIGKILL mid-mutation leaves a
# mutated job_quiesce.py behind, and the following sweep imports it at startup and uses it
# to restore whatever the dead run stranded. A mutated restorer deciding whether the user's
# mail fetch comes back is precisely the failure that module exists to prevent.
#
# conftest_guard.py is worse, and the hazard is THIS run rather than the next. It owns
# backup_path() -- where a backup is written -- and prune_orphans(), which DELETES backups
# whose source_of() no longer resolves. mutation_check calls both on every run. Pruning is
# safe only because source_of() is correct, so a mutant there makes LIVE backups look
# orphaned and removes them, destroying the only copy of the unmutated source for whatever
# tool is in flight. That is data loss on an unattended run, not a bad measurement.
RUNNER_DEPENDENCIES = {"job_quiesce.py", "conftest_guard.py"}

# A tool that opens anything for writing can silently corrupt a real data file, which is a
# higher blast radius than a hook misfiring. Recorded per tool so the report can rank by it.
_WRITER_RE = re.compile(r"os\.replace|open\([^)]*['\"][wa]['\"]|write_atomic|\.write_text\(")


def count_tests(path: Path) -> int:
    """Count test functions via AST, not a regex.

    `^def test_` misses class-nested tests entirely: it undercounted
    context_file_audit.py as 0 when it has 110.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return 0
    return sum(1 for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name.startswith("test_"))


# A tool the engine could not analyse is NOT a tool we chose not to measure. Both
# used -1, so `self_excluded` in the --targets output mixed a decision someone made
# with a failure nobody saw. Split 2026-09-03 after a night where 23 of 118 tools
# returned no verdict and the run still reported success.
SELF_EXCLUDED = -1      # deliberate: the runner, its dependencies, and
                        # any tool that refuses on purpose
ENGINE_ERROR = -2       # mutation_check could not analyse this file


def count_mutants(tool: Path) -> int:
    """A tool's mutant count, or the sentinel for why there is none. In-process.

    Reads the engine's REASON, not just the absence of a count. mutation_check refuses
    itself on purpose, which is a decision (SELF_EXCLUDED); a file it cannot read or parse
    is an engine failure (ENGINE_ERROR). Classifying on "no count" alone got this backwards
    on the first attempt and filed the deliberate refusal as a breakage.

    NO CHILD PROCESS (2026-10-06). This was `mutation_check.py <tool> --list` once per
    tool, which made `--targets` take ~170s on the real repo and wrote a backup of every
    real tool on the way. See mutation_check.count_mutants for what that cost.
    """
    try:
        return mutation_check.count_mutants(tool)
    except mutation_check.SelfMutationRefused:
        return SELF_EXCLUDED
    except (SyntaxError, ValueError, OSError):
        return ENGINE_ERROR


# ONE definition, shared with the health watchdog. See mutation_state.is_engine_failure.
is_engine_failure = mutation_state.is_engine_failure


def unmeasured_tools(rows: list[dict]) -> list[str]:
    """Distinct tools whose LATEST banked row is an engine failure. Sorted, no repeats.

    baseline.jsonl is APPEND-ONLY, so a raw pass over it counts one entry per ROW. That
    is wrong twice: a tool with six historical rows is reported six times, and a tool
    that errored once and was fixed afterwards counts forever, because nothing removes
    the old row. Observed live 2026-09-14 -- "129 UNMEASURED TOOL(S)" listing
    artifact_vocab.py six times and check_automation_health.py seven times.

    mutation_state.latest_per_tool() is this repo's single answer to "which row speaks
    for this tool", and its own docstring already warned about this double-count. It was
    added to the trend recorder and to mutation_report on 2026-09-08 and missed here,
    which made this the third copy of one domain rule -- the pattern
    feedback_consolidate_duplicated_domain_logic_and_verify_on_real_data forbids.

    Last-wins cuts both ways on purpose: a fresh error after an old clean run IS still
    unmeasured. Deduping must not become a way to hide a regression behind history.

    Deliberately NOT defensive here, and do not re-add either guard: latest_per_tool
    returns one row per tool and keeps only rows that HAVE a tool key, so a set() around
    this and an `r.get("tool") and` filter are both dead code. Measured 2026-09-14 -- each
    survived mutation, which is the definition of a line no test can defend. Leaving them
    in would mean two permanently unkillable mutants sitting in this function forever.
    """
    return sorted(r["tool"] for r in mutation_state.latest_per_tool(rows)
                  if is_engine_failure(r))


def source_fingerprint(rel: str) -> str | None:
    """A short hash of a tool's source as it is on disk now, or None if it cannot be read.

    Written into every banked row as `src`, and compared on resume. It is the tool's
    source only: a row is a statement about that file under the suite of the night it
    ran, and re-measuring every tool whenever any test file changes would mean
    re-measuring everything, every night.
    """
    try:
        return hashlib.sha1((REPO_ROOT / rel).read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def is_stale(row: dict, target: dict | None) -> bool:
    """Was this row measured on source that is no longer what is on disk?

    Resume used to be keyed on the tool's NAME alone, so a tool banked in September was
    skipped in October whatever had happened to it since. On 2026-10-06 the store held
    rows for 20 tools whose mutant count had changed: measurements of code that no longer
    existed, each reading exactly like a current one.

    A row written since then carries `src` and the answer is exact. An older row carries
    no fingerprint, and the one thing it does record about the source is the mutant count
    it was scheduled with, so it is stale when that differs from the current target
    list's count. That catches a changed count and MISSES an edit that left the count the
    same; nothing in an old row can tell those apart, and treating every old row as stale
    would throw away the whole baseline. A row that records neither is left alone for the
    same reason. A tool with no target, or whose file cannot be read, is not this
    function's question.
    """
    recorded = row.get("src")
    if target is not None and recorded:
        current = source_fingerprint(row["tool"])
        return current is not None and current != recorded
    scheduled_with = row.get("mutants")
    return (target is not None and scheduled_with is not None
            and scheduled_with != target.get("mutants"))


def stale_tools(rows: list[dict], targets: list[dict]) -> list[str]:
    """Measured tools whose source has changed since. Sorted."""
    by_tool = {t["tool"]: t for t in targets}
    return sorted(r["tool"] for r in mutation_state.latest_per_tool(rows)
                  if not is_engine_failure(r) and is_stale(r, by_tool.get(r["tool"])))


def partially_measured_tools(rows: list[dict]) -> list[str]:
    """Tools whose latest row has a verdict for some of the work and not all of it. Sorted.

    Two shapes: mutants whose tests ran out of time (`timed_out`, status
    `mutants_timed_out` when nothing survived) and an isolation pass that did not run
    (`isolation_unmeasured`). Such a row is NOT an engine failure and resume does not
    retry it, on purpose: a mutant that really hangs would cost its full time limit
    every night for ever. What it must not do is pass for a clean row, so the end of
    every sweep names these tools and the completion line carries the count.
    """
    return sorted(
        r["tool"] for r in mutation_state.latest_per_tool(rows)
        if not is_engine_failure(r)
        # "incomplete" and `unfinished` (mutation_check --max-hours, 2026-10-28): a run
        # stopped early has verdicts for only some mutants, so it must not pass as clean.
        and (r.get("timed_out") or r.get("unfinished")
             or r.get("status") in ("mutants_timed_out", "isolation_unmeasured",
                                    "incomplete")))


def completed_tools(rows: list[dict], targets: list[dict] | None = None) -> set:
    """Tool names that are genuinely DONE, for resume.

    Previously every banked tool NAME counted, whatever its status, so an errored
    tool was banked, failed one run, was skipped the next night as "already done",
    and the run after that returned 0 with the tool still unmeasured. A banked
    failure is work remaining, not work finished.

    The LATEST row speaks for a tool, as everywhere else in this file (2026-10-06). This
    took any clean row ever banked, so a tool that measured clean once and errored on a
    later run was skipped by resume while unmeasured_tools reported it unmeasured: the
    sweep exited 1 every night and never retried it.

    With `targets`, a row measured on source that has since changed is not done either.
    See is_stale.
    """
    by_tool = {t["tool"]: t for t in targets} if targets is not None else None
    return {r["tool"] for r in mutation_state.latest_per_tool(rows)
            if not is_engine_failure(r)
            and not (by_tool is not None and is_stale(r, by_tool.get(r["tool"])))}


def build_targets() -> list[dict]:
    # NO tool-level allowlist exclusion. `mutation-allow.json` is keyed per MUTANT
    # (`tools/x.py::func::OP::hash`) and mutation_check.py already honours it that way,
    # counting an allowlisted mutant as `allowlisted` rather than as a survivor. Dropping
    # the whole tool here meant justifying ONE mutant silently removed the tool from the
    # corpus forever -- and it had removed check_public_pii.py, the always-on hook that
    # keeps real names out of this PUBLIC repo, along with 8 others. Doing the right thing
    # must not delete the measurement. (2026-08-26)
    # ONE definition of "is this wired", shared with the run-time skip below. This used to
    # be a substring test over `.claude/settings.json` alone, which is wrong twice: it misses
    # anything wired in settings.local.json or the global file, and it matches a bare mention
    # anywhere in the text. The cached `h` it produced read False for check_banned_phrase.py,
    # which has been wired for months. Consolidated 2026-09-08 -- having added
    # currently_wired() below and left this one in place would have been two answers to one
    # question in a single file.
    wired = currently_wired(REPO_ROOT)

    def has_own_suite(tool: pathlib.Path) -> bool:
        """Is there a test file NAMED for this tool, or only ones that mention it?

        `mutation_check.map_tests` selects by filename AND by import reference, so a tool
        with no suite of its own still gets a survival rate -- computed from tests written
        for something else. That number is not evidence about the tool, and it reads
        exactly like a real one: on 2026-09-02 `check_email_via_skill` (23/23) and
        `open_draft` (113/113) were both reported as "tests that catch nothing" when the
        truth was "no tests at all". Recording the distinction is what stops the
        misreading; the mapping itself is doing its job and is left alone.
        """
        return bool(list((REPO_ROOT / "tests" / "scripts").glob(f"test_{tool.stem}*.py")))

    # iCloud CONFLICT COPIES ARE NOT TOOLS. This repo lives inside an iCloud-synced
    # Documents tree and rapid writes produce `<name> 2.py` duplicates
    # (reference_repo_is_inside_icloud_and_makes_conflict_copies). On 2026-09-02 a
    # `--targets` rebuild ran while 33 of them existed and admitted three, including
    # `mutation_sweep 2.py` -- a copy of THIS runner, which SELF_NAME does not match
    # because it compares against `mutation_sweep.py`. The sweep would have mutated a copy
    # of its own runner, and the other two would have failed on files deleted before the
    # run. Excluded by shape, at selection, because a target list is built once and used
    # for hours.
    conflict = re.compile(r" [23]\.py$")

    rows = []
    for tool in sorted((REPO_ROOT / "tools").glob("*.py")):
        if conflict.search(tool.name):
            continue
        rel = f"tools/{tool.name}"
        test_files = mutation_check.map_tests(tool, REPO_ROOT)
        if not test_files:
            continue
        # Recorded, not silently dropped: a -1 row lands in `self_excluded` so the
        # selected-vs-auditable accounting still names it. Measuring this file is
        # still possible -- run mutation_check.py on it directly, with no sweep in
        # flight.
        mutants = (SELF_EXCLUDED if tool.name == SELF_NAME or tool.name in RUNNER_DEPENDENCIES
                   else count_mutants(tool))
        rows.append({"tool": rel,
                     # A self-excluded row is recorded as a writer, as before the merge.
                     "w": (mutants == SELF_EXCLUDED
                           or bool(_WRITER_RE.search(tool.read_text(encoding="utf-8")))),
                     "h": tool.name in wired,
                     "own": has_own_suite(tool),
                     "tests": sum(count_tests(f) for f in test_files),
                     "test_files": len(test_files),
                     "mutants": mutants})
    # SCHEDULING, not priority. The report ranks worst-first by survivors and does its
    # own sorting, so this order only decides what gets measured per hour -- and that
    # matters because a run is often stopped or resumed rather than finished.
    #
    # Cost is mutants x mapped test files: each mutant re-runs EVERY mapped file. Measured
    # 2026-08-26 at ~8s per mutant on a 2-file tool, so the corpus is ~24h, far past one
    # night. Running the expensive tools first is actively wasteful: todo_write.py is
    # 541 mutants x 15 files = 8115 test-runs, will exceed the 120-minute cap, and a
    # timeout yields NO information at all -- where the same two hours spent on cheap
    # tools yields twenty finished measurements. Blast radius still decides what a HUMAN
    # works on next; it should not decide what a partial run spends its night on.
    rows.sort(key=lambda r: (max(r["mutants"], 0) * max(r["test_files"], 1),
                             not r["w"], not r["h"]))
    return rows


def on_ac_power() -> bool | None:
    """True on mains, False on battery, None when it cannot be determined.

    WHY THE SWEEP ASKS (2026-10-06). The launchd job runs under `caffeinate -is`, and -s
    holds the system awake only on AC power. On battery the Mac sleeps anyway and the run
    advances in 45-second wake-ups: on 2026-10-02 nine launchd jobs, both Gmail fetches
    among them, stayed unloaded for 8h20m while almost nothing was measured. The per-test
    time limit is a monotonic clock that stops during sleep, so nothing inside the run
    notices. Not starting a tool on battery is the only point where this can be decided;
    the jobs come back at once and the next scheduled run resumes.

    None is "proceed": a machine with no `pmset` is not a laptop on battery.
    """
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if "'AC Power'" in out:
        return True
    if "'Battery Power'" in out:
        return False
    return None


def repair_stranded(rel: str) -> str | None:
    """Restore a target left mutated on disk, and say so.

    `subprocess.run(timeout=)` kills the child with SIGKILL, which cannot be caught -- so
    mutation_check's SIGTERM/SIGINT/SIGHUP handler, added for exactly this class of
    failure, does not cover the sweep's own timeout path. On 2026-08-26 that left
    pipe_write.py mutated on disk with a stranded backup, and every later tool's
    `--isolation` run then tripped tests/conftest.py's refusal and was recorded as
    `isolation_failed`: 41 consecutive false findings from one timeout.

    Checked after EVERY tool, not just after a timeout. A crash that outruns the handler
    leaves the same wreckage, and the cost of looking is one stat() call.
    """
    target = REPO_ROOT / rel
    # Same function mutation_check writes with and tests/conftest.py scans -- the location
    # moved out of the working tree on 2026-09-01 and a second derivation here would have
    # silently stopped finding anything.
    backup = mutation_check.backup_path(target)
    if not backup.exists():
        return None
    os.replace(backup, target)
    return f"restored {rel} from a stranded .mutation_backup"


def _report_quiesce(action: str, res: dict) -> None:
    """Report a quiesce or restore into the log launchd writes.

    ALWAYS prints, including on success. A clean run that says nothing leaves no evidence
    the jobs ever went down, and "was the run actually protected?" becomes unanswerable
    from a 10-hour unattended log the next morning. The jobs are NAMED, not counted: the
    useful question at 08:00 is which one is still down, not how many.

    A job left down is a debt on the user's mail, not a property of the measurement, so it is
    printed rather than folded into the exit status where the sweep's own result hides it.
    """
    done = res.get("quiesced" if action == "quiesce" else "restored") or []
    stamp = time.strftime("%H:%M:%S")
    if done:
        print(f"{stamp}  {action}d {len(done)} launchd job(s): {', '.join(done)}",
              flush=True)
    else:
        print(f"{stamp}  {action}: no launchd jobs affected", flush=True)
    for note in res.get("notes") or []:
        print(f"{stamp}  {action}: {note}", flush=True)
    if res.get("failed"):
        print(f"{stamp}  !! {len(res['failed'])} launchd job(s) STILL DOWN after "
              f"{action}: {', '.join(res['failed'])} -- restore with "
              f"`bash tools/launchd/install.sh install`", flush=True)


def run_sweep(state_dir: Path, only: list[str] | None = None,
              allow_battery: bool = False) -> int:
    targets_file, out = state_dir / "targets.json", state_dir / "baseline.jsonl"
    if not targets_file.exists():
        print(f"no target list at {targets_file}; run with --targets first", file=sys.stderr)
        return 1
    targets = json.loads(targets_file.read_text(encoding="utf-8"))

    # AN EMPTY TARGET LIST IS A BROKEN GENERATION, NOT A FINISHED SWEEP (codex F2,
    # 2026-09-08). `exists()` was the only check, so a `[]` parsed fine, produced an empty
    # todo, printed SWEEP COMPLETE and returned 0 -- a clean bill of health over zero
    # measurements, which is the exact shape feedback_guard_must_hard_abort_on_empty_input
    # exists to forbid. targets.json is machine-generated, so an empty one means --targets
    # already failed and the sweep must not paper over it.
    # --only: measure a NAMED SUBSET. This exists because its absence is what produced a
    # hand-written shell runner on 2026-09-07 -- the legitimate need was "re-measure these
    # 13", the tool could only do all-or-resume, so someone wrote a loop around
    # mutation_check by hand. That loop had no resume, did not quiesce launchd, mis-captured
    # every exit status, and wrote its results to a scratchpad instead of baseline.jsonl.
    # A gate that forbids bespoke runners without this flag would be a guard over a poisoned
    # source: it would block the need instead of serving it.
    if only:
        wanted = {t if t.startswith("tools/") else f"tools/{t}"
                  for t in (n if n.endswith(".py") else f"{n}.py" for n in only)}
        known = {t["tool"] for t in targets}
        missing = sorted(wanted - known)
        if missing:
            print(f"--only names {len(missing)} tool(s) that are not in the target list: "
                  f"{', '.join(missing)}. Rebuild with --targets, or check the spelling; "
                  f"silently measuring a smaller set than you asked for is how a partial "
                  f"run gets read as a full one.", file=sys.stderr)
            return 1
        targets = [t for t in targets if t["tool"] in wanted]

    if not targets:
        print(f"target list at {targets_file} is EMPTY. A sweep over zero tools is not a "
              f"clean run, it is a broken target generation. Rebuild with --targets and "
              f"read its output before sweeping.", file=sys.stderr)
        return 1

    # LOCK BEFORE TOUCHING ANYTHING, and before the jobs come down. A second sweep that
    # quiesced launchd and then bailed on the lock would restore jobs the FIRST sweep still
    # needs down. Fired three times on 2026-09-06 with no lock at all: a second Claude Code
    # session ran mutation_check against a live sweep, producing one spurious baseline_red
    # and two suite refusals that read like corruption.
    acquired, holder = mutation_check.acquire_run_lock()
    if not acquired:
        print(f"REFUSING: another mutation run owns the tree ({holder}). "
              f"Two runs rewrite the same tools/*.py and restore from each other's backups.",
              file=sys.stderr)
        return 1

    # THE SCHEDULED JOBS COME DOWN FIRST, before any tool is mutated. gmail-fetch fires
    # every 900s and granola-auto-debrief every 3h, both shelling into the tools/*.py
    # this loop rewrites; unattended overnight that is dozens of mutant executions
    # against real Gmail and real data files. conftest guards pytest, not launchd.
    # See tools/job_quiesce.py for why the guard cannot live inside the mutated files.
    marker = state_dir / ".quiesced-jobs.json"

    def _on_signal(signum, _frame):
        # launchd SIGTERMs a job it wants gone and the user may ctrl-C the run. Neither
        # unwinds `finally` by itself; raising SystemExit does, and the `finally` below
        # is the ONE place the jobs are put back, so they are restored exactly once.
        raise SystemExit(128 + signum)

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _on_signal)
    # The takedown is INSIDE the try (2026-10-06, cross-model finding). It used to sit
    # just above it, so an exception or a signal between unloading the jobs and entering
    # the try left them down with nothing to restore them but the next morning's
    # health check. restore reads the marker quiesce writes, so restoring after a
    # takedown that never started is a no-op.
    try:
        _report_quiesce("quiesce", job_quiesce.quiesce(REPO_ROOT, marker))
        return _run_sweep_inner(targets, out, only_mode=bool(only),
                                allow_battery=allow_battery)
    finally:
        _report_quiesce("restore", job_quiesce.restore(REPO_ROOT, marker))
        # Release explicitly rather than leaning on process exit: the test suite calls
        # run_sweep many times in ONE pytest process, and a lock held past the first call
        # would refuse every later one. The OS still releases it on a crash, which is the
        # property flock was chosen for.
        mutation_check.release_run_lock()


def currently_wired(root: pathlib.Path | None = None) -> set[str]:
    """Tool basenames wired as hooks RIGHT NOW, from the union of all settings files.

    NOT the `h` flag in targets.json. That flag is a cache written when the target list was
    last built, and it goes stale: on 2026-09-08 it read False for check_banned_phrase.py,
    which has been wired for months. A safety decision -- "is mutating this file going to
    change the guard judging the session's own tool calls" -- must be answered against the
    live configuration, never a cached boolean.

    Uses check_hook_warn_tier.wired_hooks so there is ONE definition of the registry, and it
    is the union of `.claude/settings.json`, `.claude/settings.local.json` and the global
    `~/.claude/settings.json`. The previous substring test over a single file also missed
    anything wired in the other two.
    """
    try:
        import check_hook_warn_tier as hwt
    except Exception:
        return set()
    # Read the settings of the tree being SCANNED, not always the real repo's. The test
    # harness relocates this module to a throwaway repo, and a hardcoded real-repo path made
    # `build_targets` report that tree's wiring instead of the fixture's -- a flag that is
    # wrong in exactly the situation it is being tested for. Defaults to REPO_ROOT, which is
    # what production uses.
    base = pathlib.Path(root) if root is not None else REPO_ROOT
    candidates = [base / ".claude" / "settings.json",
                  base / ".claude" / "settings.local.json",
                  pathlib.Path(hwt.DEFAULT_EXTRA_SETTINGS[-1])]  # the global file
    # A registry we cannot read is not an empty registry: a parse error propagates to the
    # caller, which refuses to sweep rather than assuming nothing is wired.
    wired: dict = {}
    for sp in candidates:
        if not sp.is_file():
            continue
        for tool, events in hwt.wired_hooks(
                json.loads(sp.read_text(encoding="utf-8"))).items():
            wired.setdefault(tool, set()).update(events)
    return set(wired)


def _run_sweep_inner(targets, out: Path, only_mode: bool = False,
                     allow_battery: bool = False) -> int:

    banked = mutation_state.read_rows(out)
    # Only genuinely-measured tools count as done. A banked engine failure is work
    # remaining: counting it as complete is how one failed night became a clean run
    # two nights later with the tool never measured.
    done = completed_tools(banked, targets)
    changed = stale_tools(banked, targets)
    retrying = sorted({r["tool"] for r in banked} - done - set(changed))
    if retrying:
        print(f"{time.strftime('%H:%M:%S')}  retrying {len(retrying)} previously-errored "
              f"tool(s): {', '.join(retrying)}", flush=True)
    if changed:
        print(f"{time.strftime('%H:%M:%S')}  re-measuring {len(changed)} tool(s) whose "
              f"source changed since they were banked: {', '.join(changed)}", flush=True)

    # WIRED HOOKS ARE NEVER SWEPT (codex F3, 2026-09-08). The `h` flag was recorded at
    # target-construction time and then used only as a SORT KEY, so a wired PreToolUse guard
    # was mutated like anything else. mutation_check rewrites its target in place, so for the
    # length of that tool's run the live guard IS the mutant: every Bash/Write/Edit the user
    # or an agent issues is judged by it. Measured 2026-09-07 -- a mutant of
    # check_bare_python.py blocked a command containing no `python` token at all, with the
    # hook's real message, and cost several minutes to diagnose as anything but a regression.
    # The silent direction is worse: a mutant that never blocks leaves the gate down and
    # nothing records it.
    #
    # These are not unmeasurable. Run mutation_check.py on one directly when no session is
    # issuing tool calls. That is a deliberate, attended act; a sweep is not.
    # ONE candidate set, then split. Computing `wired` and `todo` from separate filters let
    # an already-banked wired tool fall out of both, so `--only <a wired hook>` printed
    # "0 tools to measure" with no mention of why. Found by smoke test, 2026-09-08.
    # Read the LIVE registry, and refuse to sweep if it cannot be read: an unreadable
    # settings file must not silently become "nothing is wired", which would hand every
    # guard to the mutator.
    try:
        wired_now = currently_wired()
    except Exception as exc:
        print(f"cannot determine which hooks are wired ({exc}); refusing to sweep rather "
              f"than assume none are. Fix the settings file and retry.", file=sys.stderr)
        return 1
    # Refuse on an EMPTY registry only when a settings file actually exists. An absent
    # settings file means a tree that wires nothing -- which is the normal state of the
    # throwaway repos the tests build, and there are no live guards there to protect. A
    # settings file that exists and yields nothing is the dangerous case: it means the
    # registry could not be read, and proceeding would hand every guard to the mutator.
    # (My first version refused on both and broke 22 sweep tests, 2026-09-08.)
    settings_exists = (REPO_ROOT / ".claude" / "settings.json").is_file()
    if settings_exists and not wired_now:
        print("a settings file exists but the wired-hook registry came back EMPTY, so it "
              "could not be read; refusing to sweep rather than mutate live guards.",
              file=sys.stderr)
        return 1

    candidates = [t for t in targets
                  if t["mutants"] > 0 and (only_mode or t["tool"] not in done)]
    def _is_wired(t) -> bool:
        """ONE predicate, used for both lists. Two predicates is how the same tool landed in
        `wired` and `todo` at once (smoke test, 2026-09-08): the skip list read the live
        registry while the todo list still read the stale cached flag. `or t.get("h")` keeps
        a cached True as a belt-and-braces, since a stale True is safe and a stale False is
        not."""
        return pathlib.Path(t["tool"]).name in wired_now or bool(t.get("h"))

    # SKIP WIRED HOOKS ONLY WHILE A CLAUDE CODE SESSION IS LIVE.
    #
    # The hazard is concurrency, not wired-ness. mutation_check rewrites its target in
    # place, so for the length of that tool's run the live guard IS the mutant: a mutant of
    # check_bare_python.py blocked a command containing no `python` token (2026-09-07), and
    # the silent direction is worse -- a mutant that never blocks leaves the gate down with
    # nothing recording it. An UNATTENDED run has no session issuing tool calls, so there is
    # no exposure and no reason to exclude anything.
    #
    # A blanket skip would permanently hole the baseline at 34 of 123 tools -- and those 34
    # are the guards, the tools whose survival rate matters most. `CLAUDECODE` is set in
    # every Claude Code tool call and absent under launchd, so the sweep can tell which
    # situation it is in rather than relying on an operator flag nobody remembers.
    #
    # Residual risk, stated rather than papered over: a sweep launched by hand from a plain
    # terminal sees no marker and will measure wired hooks; opening a Claude session
    # mid-sweep then reopens the window. Narrower than the blanket skip, and documented.
    session_live = bool(os.environ.get("CLAUDECODE"))
    wired = [t for t in candidates if _is_wired(t)] if session_live else []
    if wired:
        print(f"{time.strftime('%H:%M:%S')}  SKIPPING {len(wired)} WIRED hook(s) because a "
              f"Claude Code session is live (CLAUDECODE set) -- mutating a live guard makes "
              f"this session's own tool calls answer to the mutant: "
              f"{', '.join(sorted(t['tool'] for t in wired))}", flush=True)

    # An explicit --only is a RE-MEASURE request, so it overrides the resume skip: the
    # caller has said which tools they want, and answering "already banked" would silently
    # do nothing. That is exactly the case last night: all 13 were banked with stale
    # artifact numbers, and re-running them was the entire point.
    skip = {id(t) for t in wired}
    todo = [t for t in candidates if id(t) not in skip]
    print(f"{time.strftime('%H:%M:%S')}  {len(todo)} tools to measure "
          f"({len(done)} already banked, {len(wired)} wired and skipped)", flush=True)

    # Full environment, not a stripped one: unattended, a missing env var would turn into a
    # red baseline and get recorded as a finding. PYTHONIOENCODING is mandatory -- every
    # tools/*.py crashes on Unicode without it.
    # MUTATION_SWEEP_ACTIVE tells each mutation_check child that the lock is already held by
    # its parent, so it runs instead of refusing. Without it every child would bounce off
    # the lock this sweep took and the whole run would measure nothing.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           mutation_check.SWEEP_ENV: "1"}

    power_unknown_said = False
    for i, t in enumerate(todo, 1):
        # Asked before EVERY tool, not once at the start: the charger comes out mid-run.
        # A tool already in flight is allowed to finish, so the exposure is one tool.
        power = None if allow_battery else on_ac_power()
        if power is None and not allow_battery and not power_unknown_said:
            # Proceeding on "unknown" is a choice, so it is written down where the
            # morning read will see it. Refusing instead would stop every run on a
            # machine with no pmset; a Mac whose pmset stopped answering is the rarer case.
            print(f"{time.strftime('%H:%M:%S')}  power source UNKNOWN (pmset gave no "
                  f"reading); measuring anyway. If this Mac is on battery the run will "
                  f"stall in sleep.", flush=True)
            power_unknown_said = True
        if power is False:
            print(f"{time.strftime('%H:%M:%S')}  STOPPING ON BATTERY POWER before "
                  f"[{i}/{len(todo)}] {t['tool']}: {len(todo) - i + 1} tool(s) not started. "
                  f"The Mac sleeps on battery whatever caffeinate asks, and the launchd "
                  f"jobs would stay unloaded for the whole stretched run. Plug in and "
                  f"re-run, or pass --allow-battery.", flush=True)
            return 1
        start = time.time()
        timed_out = False
        # Taken BEFORE the child runs: the child rewrites this file for the whole
        # measurement, and the row has to name the source that was measured.
        fingerprint = source_fingerprint(t["tool"])
        try:
            # Reaping variant, NOT subprocess.run. A plain run() timeout SIGKILLs only the
            # mutation_check child; the pytest it spawned and everything pytest spawned
            # survive, reparent to launchd, and hold a core forever. Observed 2026-09-06:
            # check_prep_doc.py orphaned four seconds into a run, still at 98.8% CPU 36
            # minutes later, after the sweep itself had exited. This call site is the outer
            # one -- mutation_check has the same fix internally, but a timeout HERE kills
            # mutation_check before its own handler can reap, so the subtree needs killing
            # from this level too.
            proc = mutation_check._run_reaping_descendants(
                [sys.executable, "tools/mutation_check.py", t["tool"], "--isolation", "--json"],
                env, TOOL_TIMEOUT, cwd=REPO_ROOT,
                # The child is a runner too: outwait its grace and drain, so its own
                # SIGKILL of its pytest group fires before ours (Fable F1 on S4).
                stop_grace=mutation_check.NESTED_STOP_GRACE)
            stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
        except subprocess.TimeoutExpired:
            stdout, stderr, rc, timed_out = "", "", None, True

        base = {k: t[k] for k in ("tool", "w", "h", "tests", "mutants")}
        base["own"] = t.get("own")
        base |= {"elapsed": round(time.time() - start, 1), "rc": rc, "src": fingerprint}

        # Before the next tool starts: a mutated file left here contaminates every
        # measurement after it, not just this one.
        repaired = repair_stranded(t["tool"])
        if repaired:
            base["repaired"] = repaired
            print(f"{time.strftime('%H:%M:%S')}  REPAIRED {repaired}", flush=True)

        if timed_out:
            # An empty or skipped scan is never a clean result.
            rec = {**base, "status": "UNAUDITED_TIMEOUT",
                   "note": f"exceeded {TOOL_TIMEOUT}s; NOT clean, just unmeasured"}
        else:
            try:
                d = json.loads(stdout)
                rec = {**base, "status": d.get("status"), "killed": d.get("killed"),
                       "survived": d.get("survived"), "weak": d.get("weak_kill_count"),
                       # Carried, not dropped. mutation_check recovers a previous crash's
                       # wreckage at ITS startup, so `repaired` below (which only sees what
                       # is left AFTER a tool) stays None and the run looks pristine. An
                       # unattended run that quietly fixes itself teaches you the crash was
                       # harmless. Same omission class as isolation_refused, which made a
                       # 108-tool sweep report a status its own record could not explain.
                       "recovered_stranded_file": d.get("recovered_stranded_file"),
                       "isolation_refused": d.get("isolation_refused"),
                       "isolation_failures": d.get("isolation_failures"),
                       # Same omission, third time (2026-10-06): the row could read
                       # `isolation_unmeasured` or `mutants_timed_out` with nothing
                       # saying which file or how many mutants.
                       "isolation_timed_out": d.get("isolation_timed_out"),
                       "timed_out": d.get("timed_out"),
                       # Carried so a --max-hours stop stays visible after banking.
                       "unfinished": d.get("unfinished"),
                       # How long the unmutated suite took, against the limit it ran
                       # under. "Night runs are about twice as slow" was inferred from
                       # two leftover backups; this makes it a number per tool per night.
                       "baseline_seconds": d.get("baseline_seconds"),
                       "timeout": d.get("timeout"),
                       "assertion_free_tests": d.get("assertion_free_tests"),
                       "tautological_assertions": d.get("tautological_assertions"),
                       "survivors": d.get("survivors") or [],
                       # WHY, not just THAT. mutation_check returns a structured
                       # error -- code (baseline_red | no_tests |
                       # self_mutation_refused), a message, and the mapped tests --
                       # and this record dropped all three, keeping only
                       # status="error". On 2026-09-03 that left 23 unexplained
                       # errors in the baseline, undiagnosable after the fact
                       # because the reason was never written down. The code is the
                       # entire difference between "this tool has no tests" and
                       # "this tool's tests were already failing".
                       "code": d.get("code"),
                       "message": d.get("message"),
                       "error_tests": d.get("tests") if d.get("status") == "error" else None,
                       # WHICH test died, not just which were mapped. error_tests lists
                       # every mapped file, so on 2026-09-24 five nights of baseline_red
                       # named no culprit, while mutation_check had printed the failing
                       # node id every night and this record dropped it.
                       "failed_tests": d.get("failed_tests"),
                       "output_tail": (d.get("output_tail") or "")[-2000:] or None,
                       "stderr": stderr[-1000:] if d.get("status") != "ok" else None}
            except (json.JSONDecodeError, AttributeError) as exc:
                rec = {**base, "status": "UNAUDITED_ERROR", "error": str(exc)[:200],
                       "stdout": stdout[-1000:], "stderr": stderr[-1000:]}

        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"{time.strftime('%H:%M:%S')}  [{i}/{len(todo)}] {t['tool']}: "
              f"status={rec.get('status')} survived={rec.get('survived')} "
              f"of {t['mutants']} ({base['elapsed']}s)"
              + (f" timed_out={rec['timed_out']}" if rec.get("timed_out") else "")
              + (f" code={rec.get('code')} first_failed={(rec.get('failed_tests') or [None])[0]}"
                 if rec.get("status") == "error" else ""), flush=True)

    # Re-read the bank: a completed pass over a corpus that still contains
    # unmeasured rows is not a successful sweep, whether they errored tonight or on
    # a previous night. Genuine SURVIVORS are not failures -- that is the tool
    # working, and mutation_check's own exit 2 already reports them.
    final = mutation_state.read_rows(out)
    unaudited = unmeasured_tools(final)
    partial = partially_measured_tools(final)
    if partial:
        print(f"{time.strftime('%H:%M:%S')}  {len(partial)} TOOL(S) PARTLY MEASURED "
              f"(mutants that timed out, or an isolation pass that did not run): "
              f"{', '.join(partial)}. Not retried automatically; re-measure with --only.",
              flush=True)
    if unaudited:
        print(f"{time.strftime('%H:%M:%S')}  SWEEP COMPLETE WITH {len(unaudited)} "
              f"UNMEASURED TOOL(S): {', '.join(unaudited)}", flush=True)
        return 1
    print(f"{time.strftime('%H:%M:%S')}  SWEEP COMPLETE"
          + (f" WITH {len(partial)} PARTLY MEASURED" if partial else ""), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE,
                    help="where targets.json and baseline.jsonl live (default: the gitignored "
                         "store named by tools/mutation_state.py)")
    ap.add_argument("--only", nargs="+", metavar="TOOL",
                    help="measure only these tools (bare name, or tools/NAME.py). Overrides "
                         "the resume skip, so an already-banked tool IS re-measured. Use "
                         "this instead of writing a loop around mutation_check.py.")
    ap.add_argument("--targets", action="store_true",
                    help="rebuild the target list and exit, running no mutations")
    ap.add_argument("--allow-battery", action="store_true",
                    help="measure even on battery power. Off by default: on battery the "
                         "Mac sleeps mid-run and the scheduled jobs stay unloaded for hours.")
    args = ap.parse_args(argv)

    args.state_dir.mkdir(parents=True, exist_ok=True)
    if args.targets:
        # Under the tree lock, and refuse rather than wait. A target list counted while
        # another run is rewriting a tool records a MUTANT's shape as that tool's mutant
        # count. The per-tool --list child used to queue on this lock; counting in-process
        # must keep the property.
        #
        # A --targets started by a TEST that a mutation run is executing sits under that
        # run's lock, so asking for it would be the run refusing itself. The holder says so
        # with LOCK_HELD_ENV, a signal only read-only callers honour; it does not open the
        # lock for anything that mutates (see mutation_check.LOCK_HELD_ENV).
        under_a_holder = bool(os.environ.get(mutation_check.LOCK_HELD_ENV))
        if not under_a_holder:
            acquired, holder = mutation_check.acquire_run_lock()
            if not acquired:
                print(f"REFUSING: another mutation run owns the tree ({holder}). A target "
                      f"list built now could count a mutated file. Re-run when it finishes.",
                      file=sys.stderr)
                return 1
        try:
            rows = build_targets()
        finally:
            if not under_a_holder:
                mutation_check.release_run_lock()
        (args.state_dir / "targets.json").write_text(
            json.dumps(rows, indent=1), encoding="utf-8")
        auditable = [r for r in rows if r["mutants"] > 0]
        broken = [r["tool"] for r in rows if r["mutants"] == ENGINE_ERROR]
        print(json.dumps({"status": "error" if broken else "ok",
                          "selected": len(rows),
                          "auditable": len(auditable),
                          "self_excluded": [r["tool"] for r in rows
                                            if r["mutants"] == SELF_EXCLUDED],
                          "engine_errors": broken,
                          "writers": sum(r["w"] for r in auditable),
                          "hooked": sum(r["h"] for r in auditable),
                          "mutants": sum(r["mutants"] for r in auditable)}, indent=2))
        # A target list built over tools the engine could not read is not a target
        # list. Fail here rather than measuring a silently smaller corpus.
        return 1 if broken else 0
    return run_sweep(args.state_dir, only=args.only, allow_battery=args.allow_battery)


if __name__ == "__main__":
    sys.exit(main())
