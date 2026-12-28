"""Session-wide guards for the test suite.

Currently one: refuse to run while a mutation run owns a source file.
"""
import errno
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# The location policy is the user's (data/location.yaml, gitignored). Tests run under a
# fixed fixture copy of the policy the scanner tests were written against, so they check
# the same behaviour in any checkout; a test of another policy sets its own path.
os.environ.setdefault("JOBSEARCH_LOCATION_CONFIG",
                      str(REPO_ROOT / "tests/fixtures/location/sf-policy.yaml"))

# Single source of truth for the refusal code and for what counts as a stranded backup,
# shared with tools/mutation_check.py, which matches on the exit code. See that module.
sys.path.insert(0, str(REPO_ROOT / "tools"))
from conftest_guard import (  # noqa: E402
    CONFTEST_REFUSAL, orphan_backups, source_of, stranded_backups,
)

# No test process leaves a file in the shared lock folder (2026-12-27). inbox_lock.py makes one
# permanent file per locked path and a test locks new temporary paths on every run, so the
# folder's own entry had grown to 253 MB and a listing did not end. Three parts:
#   1. at import, so before any test module loads inbox_lock, JOBSEARCH_LOCK_DIR points at a
#      temporary folder; child processes inherit it and pytest_unconfigure removes it;
#   2. a child whose own environment would lead it to the shared folder gets the variable too;
#   3. an open in the shared folder by this process is refused, and the test fails by name.
# Not covered: a command that a CHILD starts with an emptied environment.
LOCK_DIR_ENV = "JOBSEARCH_LOCK_DIR"
_HOME = os.path.expanduser("~")
SHARED_LOCK_DIR = os.path.join(_HOME, ".cache", "jobsearch-locks")


def _leads_to_shared_locks(env) -> bool:
    """True when inbox_lock, run with `env`, would use the owner's shared lock folder."""
    chosen = env.get(LOCK_DIR_ENV) or os.path.join(env.get("HOME", _HOME), ".cache", "jobsearch-locks")
    return os.path.realpath(chosen) == os.path.realpath(SHARED_LOCK_DIR)


_made_lock_dir = None
if _leads_to_shared_locks(os.environ):
    _made_lock_dir = os.environ[LOCK_DIR_ENV] = tempfile.mkdtemp(prefix="jobsearch-test-locks-")
TEST_LOCK_DIR = os.environ.get(LOCK_DIR_ENV)
_shared_lock_opens = []


def _refuse_shared_lock_open(event, args):
    if event == "open" and isinstance(args[0], str) and args[0].startswith(SHARED_LOCK_DIR + os.sep):
        _shared_lock_opens.append(args[0])
        raise PermissionError(f"a test may not open a file in the shared lock folder: {args[0]}")


def _keep_children_off_shared_locks():
    """Wrap subprocess.Popen, which run, call and check_output all go through."""
    real = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        # env is the 11th parameter of Popen.
        given = args[10] if len(args) > 10 else kwargs.get("env")
        env = os.environ if given is None else given
        if _leads_to_shared_locks(env):
            env = {**env, LOCK_DIR_ENV: TEST_LOCK_DIR}
            if len(args) > 10:
                args = (*args[:10], env, *args[11:])
            else:
                kwargs["env"] = env
        real(self, *args, **kwargs)

    subprocess.Popen.__init__ = init


# Tests that check a tool against the owner's REAL data (the "verified on real data, not
# fixtures" rule) declare the data they need: `@pytest.mark.live_data(<path>, ...)`, each
# path absolute or relative to the repo root. Before 2026-10-28 such tests failed in a
# linked worktree, which has none of the gitignored files, so every mutation run there
# stopped at baseline_red (plan A1, output/mutation-parallel-102826/plan.md). From then
# until 2026-11-25 they skipped in EVERY linked worktree, data or not, so a worktree that
# had the data (a symlinked memory tier, the home-folder tier) still skipped the check
# (Codex/Grok S1 rounds 1-5). Now the data decides (S1, 2026-11-25; org b7 ruling, option 2):
#   every path present                         -> RUN, in any checkout;
#   one absent, not the owner's data checkout  -> SKIP "not the owner's data checkout" (a
#                                                 public clone: no live memory tier);
#   one absent, the owner's linked worktree    -> SKIP, absent in this checkout;
#   one absent, the owner's main checkout      -> FAIL: that is where the data lives;
#   no path declared                           -> FAIL: a live test must say what it reads.
# "The owner's data checkout" = the live memory tier of this repo's main checkout exists
# (hook_runtime.claude_project_dir). Blind spot: the owner on a fresh machine before the
# tier exists skips instead of failing; the LIVE_DATA_SKIP count in suite_record shows it.
# Every skip reason starts with LIVE_DATA_SKIP, which suite_record counts.
LIVE_DATA_SKIP = "LIVE-DATA-ABSENT"


def _is_linked_worktree(root: Path) -> bool:
    """A linked worktree has a `.git` FILE pointing at the main repo; the main checkout has
    a `.git` directory."""
    return (root / ".git").is_file()


def _is_owner_checkout(root: Path) -> bool:
    """True when the live memory tier of root's main checkout exists on this machine."""
    from hook_runtime import claude_project_dir
    from vault_paths import main_checkout
    return (claude_project_dir(main_checkout(root)) / "memory").is_dir()


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "live_data(*paths): reads the owner's gitignored data at these paths; "
                   "runs when they exist; see tests/conftest.py for skip and fail")
    _keep_children_off_shared_locks()
    sys.addaudithook(_refuse_shared_lock_open)


def pytest_unconfigure(config):
    if _made_lock_dir:
        shutil.rmtree(_made_lock_dir, ignore_errors=True)


def pytest_runtest_teardown(item):
    if _shared_lock_opens:
        opened = ", ".join(_shared_lock_opens)
        _shared_lock_opens.clear()
        pytest.fail(f"{item.name} opened a file in the shared lock folder: {opened}. Leave "
                    f"{LOCK_DIR_ENV} set, or point it at tmp_path.", pytrace=False)


def live_data_verdict(paths, root: Path, linked: bool, owner: bool) -> tuple[str, str]:
    """('run' | 'skip' | 'fail', reason) for a live_data test needing `paths`."""
    if not paths:
        return "fail", ("@pytest.mark.live_data needs the paths the test reads, e.g. "
                        "@pytest.mark.live_data('data/goals.md')")
    missing = []
    for p in paths:
        path = Path(p).expanduser()
        if not (path if path.is_absolute() else root / path).exists():
            missing.append(str(p))
    if not missing:
        return "run", ""
    if not owner:
        return "skip", (f"{LIVE_DATA_SKIP}: not the owner's data checkout (no live memory "
                        f"tier); absent: {', '.join(missing)}")
    if linked:
        return "skip", f"{LIVE_DATA_SKIP}: absent in this checkout: {', '.join(missing)}"
    return "fail", f"live data missing in the main checkout: {', '.join(missing)}"


def pytest_runtest_setup(item):
    mark = item.get_closest_marker("live_data")
    if mark is None:
        return
    verdict, reason = live_data_verdict(mark.args, REPO_ROOT, _is_linked_worktree(REPO_ROOT),
                                        _is_owner_checkout(REPO_ROOT))
    if verdict == "skip":
        pytest.skip(reason)
    if verdict == "fail":
        pytest.fail(reason, pytrace=False)


# Set by tools/mutation_check.py in the env of the pytest subprocesses it spawns.
# Those runs are SUPPOSED to see a mutated tree -- that is the whole mechanism.
MUTATION_ENV = "MUTATION_CHECK_ACTIVE"


@pytest.fixture(scope="session", autouse=True)
def _draft_captures_go_to_a_throwaway_store(tmp_path_factory):
    """No test, and no tool a test starts, writes into the real output/draft-captures/.

    tools/draft_capture.py records drafts on the way out, and tools that every CV or email
    passes through call it. A test that runs one of those tools as a subprocess therefore
    wrote a "first draft" record into the real store: on 2026-10-06 one existing CV test,
    run once per mutant by a mutation check, left about 150 of them there within two
    minutes of the capture step being added. Set here, for the whole session and inherited
    by every child process, so a new test cannot forget it.
    """
    # A confirmed send can also open an EIC review (tools/eic_review.py), so its store and its
    # address list are redirected the same way. On 2026-10-30 mutation runs left 13 open
    # reviews in the real store, each of which would block every published-post write.
    isolated = {
        "DRAFT_CAPTURE_DIR": str(tmp_path_factory.mktemp("draft-captures")),
        "EIC_REVIEW_DIR": str(tmp_path_factory.mktemp("eic-reviews")),
        "EIC_REVIEWERS_PATH": str(tmp_path_factory.mktemp("eic-config") / "absent.txt"),
        # gmail_fetch.py notes which threads a session has read, and open_draft.py reads it.
        "MAIL_READ_PATH": str(tmp_path_factory.mktemp("mail-read") / "mail-read.jsonl"),
        # mutation_check.py adds a row per finished run to the main checkout's own file.
        "MUTATION_RESULT_ROWS": str(tmp_path_factory.mktemp("mutation-rows") / "results.jsonl"),
    }
    # A suite started by a Claude session and one started at a terminal behave the same: a
    # test that is about a session sets its own id.
    previous = {name: os.environ.get(name) for name in (*isolated, "CLAUDE_CODE_SESSION_ID")}
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    os.environ.update(isolated)
    yield
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


@pytest.fixture(scope="session")
def _capture_stores(tmp_path_factory):
    """The one folder that holds every test's capture store, and the number of the next one."""
    return tmp_path_factory.mktemp("capture-stores"), itertools.count()


@pytest.fixture(autouse=True)
def _each_test_gets_its_own_capture_store(_capture_stores, monkeypatch):
    """A fresh, empty draft-capture store for every test (page DP-121326-S7-1 v582, G77 d).

    draft_capture.store_dir() now returns the MAIN checkout's output/draft-captures unless
    DRAFT_CAPTURE_DIR is set, and `log` reads that store for a contact's pending draft. The
    session-wide folder above keeps a test off the live store but is shared, so one test's
    unconfirmed draft for a contact blocked the next test's log for the same name. A folder
    per test removes both. A test that sets its own DRAFT_CAPTURE_DIR still wins.

    Not tmp_path_factory.mktemp per test: it lists every folder already in pytest's base
    folder to number the next one, so each test cost more than the one before.
    """
    parent, numbers = _capture_stores
    store = parent / str(next(numbers))
    store.mkdir(mode=0o700)
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(store))


STUB_RC = 97


@pytest.fixture(scope="session", autouse=True)
def _model_clis_are_stubs(tmp_path_factory):
    """Every model CLI a test can resolve is a stub, first on PATH, for the whole session.

    WHY (2026-12-06). 26 tests in test_codex_verify.py and test_model_experiment.py resolved
    the REAL claude / codex binary through codex_verify.resolve_binary, while stubbing the
    subprocess call itself. Claude Code updated itself in the middle of three suite runs,
    the claude binary was absent for a moment, and two branches failed their landing suites
    on code neither touched (1 and 2 failures of about 22,400). A test result must not
    depend on what is installed on the machine or on when an installer runs. The stub exits
    STUB_RC, so a test that really runs a model fails by name instead of calling it.

    Tests of the lookup itself patch shutil.which and EXTRA_BIN_DIRS; that later patch wins.
    Names come from codex_verify.MODELS, so a model added there is stubbed here. Several
    tests run pytest in a throwaway repo holding a copy of this file and no codex_verify;
    there is no model CLI to resolve there, so the guard yields None.
    tests/scripts/test_model_cli_stubs.py fails if it ever yields None in this repo.
    """
    try:
        import codex_verify
    except ModuleNotFoundError:
        yield None
        return
    bindir = tmp_path_factory.mktemp("model-cli-stubs")
    for name in sorted({m.argv[0] for m in codex_verify.MODELS.values()}):
        stub = bindir / name
        stub.write_text(f"#!/bin/sh\necho 'test stub for {name}: no test may run a real "
                        f"model CLI' >&2\nexit {STUB_RC}\n", encoding="utf-8")
        stub.chmod(0o755)
    previous = os.environ.get("PATH")
    os.environ["PATH"] = str(bindir) + os.pathsep + (previous or "")
    yield bindir
    if previous is None:
        os.environ.pop("PATH", None)
    else:
        os.environ["PATH"] = previous


# The owner's real tables. `data/` is gitignored and holds live state; in a scratch
# worktree whose data/ is a symlink to the real folder, a test there writes the real file.
REAL_TABLES = ("job-todos.md", "job-pipeline.md", "outreach-log.md", "networking.md")


def _fingerprints() -> dict:
    out = {}
    for name in REAL_TABLES:
        try:
            st = (REPO_ROOT / "data" / name).stat()          # follows a symlinked data/
        except OSError:
            continue
        out[name] = (st.st_mtime_ns, st.st_size)
    return out


def _changed_tables(before: dict, after: dict) -> list:
    """Tables whose fingerprint differs, including ones created or deleted.

    Over the union of both key sets: comparing over the after-keys only let a test that
    deleted a real table pass (cross-model finding 647.F1, 2026-10-26).
    """
    return sorted(n for n in set(before) | set(after) if before.get(n) != after.get(n))


def _table_writes_are_denied() -> bool:
    """True when a sandbox refuses this process every write to a real table.

    land_branch.py's preflight runs the live-data tests that way, so a table that changed
    there was changed by another session. Asked of the kernel, not read from a variable, so
    nothing can be set to turn the check off. Outside a sandbox the open succeeds on the
    owner's real file: O_WRONLY only (no O_TRUNC, no O_CREAT), closed at once, nothing
    written. A sandbox refuses with EPERM; a read-only file gives EACCES and does not count,
    because it can still be replaced.
    """
    denied = False
    for name in REAL_TABLES:
        try:
            fd = os.open(REPO_ROOT / "data" / name, os.O_WRONLY)
        except FileNotFoundError:
            continue
        except OSError as e:
            if e.errno != errno.EPERM:
                return False
            denied = True
        else:
            os.close(fd)
            return False
    return denied


@pytest.fixture(autouse=True)
def _no_test_writes_the_real_tables(request):
    """Fail the test that changes one of the owner's real data tables.

    WHY (2026-10-25). Two tests ran tools/scan_promotion_candidates.py in cron mode with
    `--repo-root .`, so every suite and mutation run added a "Memory refresh" row to the
    real data/job-todos.md: 358 such rows in the 2026-10-22 backup, 2,009 three days
    later. The 2026-10-06 draft-capture leak above was the same class, fixed for one
    folder. This covers the class: a test that writes a real table fails, by name.

    Mutation runs are checked too: most of those 2,009 rows came from them, and a mutant
    that makes a tool write the real file should fail.
    """
    before = _fingerprints()
    yield
    changed = _changed_tables(before, _fingerprints())
    if changed and not _table_writes_are_denied():
        pytest.fail(f"{request.node.nodeid} changed the real data/{', data/'.join(changed)}. "
                    "Point the tool at tmp_path (--repo-root, or the tool's path override) "
                    "instead of the repo. If another process wrote the file at the same "
                    "moment, rerun this test alone to confirm.", pytrace=False)


def _show(backup: Path) -> str:
    """Render a backup as the SOURCE file it protects, repo-relative where possible.

    Backups live outside the working tree since 2026-09-01, so `relative_to(REPO_ROOT)` on
    the backup path itself raises ValueError -- and the backup's own filename is a
    percent-encoded absolute path, which is not what a reader needs. The source is.
    """
    src = source_of(backup)
    try:
        return f"{src.relative_to(REPO_ROOT)}  (backup: {backup})"
    except ValueError:
        return f"{src}  (backup: {backup})"


def _stranded_backups() -> list[Path]:
    """Backup files left by tools/mutation_check.py that mean the tree is really mutated.

    The tool copies <target> to <target>.mutation_backup for the duration of a run and
    rewrites the target in place. Such a backup means one of two things, and both
    invalidate a test result: a run is in progress right now, or a previous run crashed
    and left the tree mutated.

    A backup whose implied source does NOT exist is an orphan and is deliberately excluded
    -- it cannot be an active mutation, and treating one as if it were cost a 108-tool
    sweep its entire isolation signal on 2026-08-31. See tools/conftest_guard.py.
    """
    return stranded_backups(REPO_ROOT)


@pytest.fixture(scope="session", autouse=True)
def _refuse_to_run_under_an_active_mutation(request):
    """Fail loudly when the source tree is mid-mutation.

    WHY THIS EXISTS (2026-08-24). tools/mutation_check.py rewrites its target in place via
    an AST round-trip. A mutation run was backgrounded and tests were run against the same
    file, which produced, in order:

      1. the identical pytest command giving 11 failures and then 110 passes minutes apart;
      2. one of those failures read as "the PII hook now lets leaks through" -- it did not,
         the hook source was simply mutated at that instant;
      3. the nondeterminism blamed on pytest-randomly, which is NOT INSTALLED, so the
         `-p no:randomly` flag that appeared to fix it was a silent no-op and the whole
         A/B comparison built on it was meaningless;
      4. a snapshot copy taken during the run that was itself a mutant -- detectable only
         because the AST round-trip drops the shebang line.

    Every one of those is a false conclusion drawn from a green or red suite that was
    measuring a file nobody intended to test. The failure mode is not "tests are flaky",
    it is "the artifact under test changed underneath the runner", and it is invisible
    unless something looks for the backup file.

    Rule: memory/feedback_inplace_mutator_invalidates_concurrent_runs.md
    """
    if os.environ.get(MUTATION_ENV):
        return  # spawned BY mutation_check; seeing a mutated tree is the point

    stranded = _stranded_backups()
    orphans = orphan_backups(REPO_ROOT)
    if not stranded:
        if orphans:
            # Junk, not an in-flight mutation, so it must not halt the run -- but it is
            # still junk, and staying silent is how one of these sat in the tree long
            # enough to void a whole sweep's isolation signal.
            #
            # Written through the terminal reporter, NOT print(): pytest captures stdout
            # from a session fixture, so a print here is invisible in a default run --
            # which would make this exactly the kind of warning nobody ever sees that the
            # project's hook-tier rule exists to forbid. Verified by
            # test_the_orphan_note_is_actually_VISIBLE_in_default_output.
            junk = "\n".join(f"    {_show(p)}" for p in orphans)
            msg = (
                "\nNOTE: orphaned mutation backup(s) present -- no source file beside "
                "them, so\nthey do not indicate a live mutation and are NOT blocking "
                f"this run:\n{junk}\nDelete them; they are stale copies.\n"
            )
            reporter = request.config.pluginmanager.get_plugin("terminalreporter")
            if reporter is not None:
                reporter.write_line(msg, yellow=True)
            else:
                print(msg)
        return

    names = "\n".join(f"    {_show(p)}" for p in stranded)
    pytest.exit(
        "\n"
        "REFUSING TO RUN: a mutation run owns the source tree.\n\n"
        "Found mutation_check backup file(s):\n"
        f"{names}\n\n"
        "One of two things is true, and both make this run's result meaningless:\n"
        "  (a) tools/mutation_check.py is running right now -- the file under test is\n"
        "      mutated at this instant, so pass/fail says nothing about your code; or\n"
        "  (b) a previous run crashed and left the tree mutated.\n\n"
        "For (a): wait for it to finish -- `ps aux | grep \"[m]utation_check\"`.\n"
        "For (b): re-run mutation_check on that target; it restores stranded backups on\n"
        "         startup (recover_if_stranded), or restore the .mutation_backup by hand.\n\n"
        "Do NOT delete the backup to make this message go away: it is the only copy of\n"
        "the unmutated source while a run is in flight.\n",
        returncode=CONFTEST_REFUSAL,
    )
