"""Tests for tools/mutation_check.py — the gate that asks whether tests test anything.

Dogfooding matters here more than usual: a tool that demands mutation evidence and has
none itself is the exact hypocrisy it exists to detect.

The properties worth protecting, in order:
  1. It must RESTORE the target file, always. It mutates a live file in place, so a
     bug here corrupts source.
  2. It must be DETERMINISTIC. A gate that reports different mutants per run cannot be
     a gate.
  3. It must distinguish a kill-by-assertion from a kill-by-crash, and must NOT report
     an unparseable reason as "nothing was asserted" — a false accusation sends someone
     to rewrite a correct test.
  4. A survivor must fail the run unless allowlisted WITH a reason.
"""
import json
import os
import re
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_check.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))
import mutation_check as mc  # noqa: E402


def _run(args, cwd=None, env_extra=None):
    """Spawn mutation_check.py in a DETERMINISTIC environment.

    MUTATION_CHECK_ACTIVE is stripped, never inherited. It is the flag `run_tests` sets to
    exempt its own subprocesses from the conftest stranded-backup refusal, so when these
    tests are themselves run from inside a mutation run, the ambient value leaks into every
    subprocess spawned here and silently changes what is being tested.

    THE INCIDENT (2026-08-27). The corpus sweep banked 109 tools and MEASURED only 101.
    Eight returned `baseline_red` in ~21s, which reads as "this tool's suite is broken" and
    is not what happened: 7 of the 8 map `test_mutation_check.py`, whose refusal test needs
    conftest to actually refuse. Under an inherited MUTATION_CHECK_ACTIVE the refusal never
    fires, `isolation_refused` is never recorded, the assertion fails, and mutation_check
    declares the baseline red for a tool whose own tests are entirely green. The suite
    passed standalone every time, which is exactly why it went unnoticed: the failure only
    exists when the tool runs itself.

    Stripping it here makes these tests measure the tool's behaviour rather than the
    caller's environment. Do NOT replace this with `{**os.environ}`.

    MUTATION_SWEEP_ACTIVE is stripped for the same reason (2026-10-06). Under the nightly
    sweep every test inherits it, and it makes acquire_run_lock return success without
    taking the lock, so each nested run here skipped the lock it exists to exercise. Every
    call that reaches the lock passes `cwd`, and the lock is keyed per repo root, so a
    nested run takes its own throwaway tree's lock and never waits on the sweep's.

    CLAUDECODE is stripped too (2026-10-22): it decides the live-wired-target refusal, and
    is set when a Claude session runs this suite and unset under launchd. Tests that need
    it pass `env_extra`.
    """
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE",
                        "MUTATION_CACHE_DIR")}
    env["PYTHONIOENCODING"] = "utf-8"
    if cwd:
        env["MUTATION_REPO_ROOT"] = str(cwd)
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                       cwd=str(cwd or REPO_ROOT), env=env)
    return r


# --- 1. safety: the target file must survive --------------------------------

def _live_tool_copy(tmp_path):
    """A byte-copy of a REAL tool and its REAL test file, in a throwaway repo.

    These two tests used to run against `tools/vault_paths.py` ITSELF. That makes an
    ordinary `pytest tests/` run a live in-place mutation of a live tool, and on
    2026-08-26 it fired: the suite ran while the corpus sweep was mid-flight, the nested
    mutation run collided with the outer one, and vault_paths.py was left MUTATED on disk
    for two hours -- with NO .mutation_backup, so every stranded-backup check reported the
    tree clean. vault_paths.py is the single resolver for the personal-vault root, used by
    granola_auto_debrief (launchd, every 3h), living_log_append and personal_todo_write.

    Copying keeps what the test was actually for -- a real tool, real complexity, a real
    test file, not a toy -- and removes the live blast radius entirely.
    """
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "scripts").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "vault_paths.py"
    src.write_bytes((REPO_ROOT / "tools" / "vault_paths.py").read_bytes())
    t = tmp_path / "tests" / "scripts" / "test_vault_paths.py"
    t.write_bytes((REPO_ROOT / "tests" / "scripts" / "test_vault_paths.py").read_bytes())
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    # conftest.py imports tools/conftest_guard.py (the single source of the refusal code
    # and of what counts as a stranded backup), resolved relative to ITS OWN repo root --
    # which here is tmp_path. Without this the copied conftest raises ImportError, pytest
    # cannot collect, and mutation_check returns an error dict with no isolation keys at
    # all. Added 2026-09-01 when exactly that broke
    # test_a_conftest_refusal_is_not_reported_as_an_isolation_failure.
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    return src, t


def test_target_file_is_restored_byte_for_byte(tmp_path):
    """It rewrites the file in place. If this property breaks, the tool corrupts source."""
    target, t = _live_tool_copy(tmp_path)
    before = target.read_bytes()
    _run([str(target), "--tests", str(t)], cwd=tmp_path)
    assert target.read_bytes() == before


# --- 2. determinism ---------------------------------------------------------

def test_mutant_enumeration_is_deterministic():
    import ast
    src = (REPO_ROOT / "tools" / "vault_paths.py").read_text(encoding="utf-8")
    a = mc.enumerate_mutants(ast.parse(src))
    b = mc.enumerate_mutants(ast.parse(src))
    assert a == b and a == sorted(set(a)), "enumeration must be stable and de-duplicated"


def test_mutant_key_survives_line_drift():
    """The key must not be the line number, which changes on every edit above it."""
    k1 = mc.mutant_key("tools/x.py", "f", "IF_FALSE", "    if a and b:")
    k2 = mc.mutant_key("tools/x.py", "f", "IF_FALSE", "if a and b:")
    assert k1 == k2, "leading whitespace must not change identity"
    assert mc.mutant_key("tools/x.py", "g", "IF_FALSE", "if a and b:") != k1


# --- 3. kill classification -------------------------------------------------

def _fixture_pair(tmp_path, test_body):
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text("def classify(n):\n    if n > 0:\n        return 'pos'\n    return 'neg'\n",
                   encoding="utf-8")
    t = tmp_path / "test_subject.py"
    t.write_text(textwrap.dedent(test_body), encoding="utf-8")
    return src, t


def test_assertion_kill_is_not_reported_as_weak(tmp_path):
    """A test that ASSERTS an output value must register as a strong kill."""
    src, t = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
    """ % (tmp_path / "tools"))
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    d = json.loads(r.stdout)
    assert d["killed"] >= 1
    assert d["weak_kill_count"] == 0, f"assertion kills misreported as weak: {d['weak_kills']}"


def test_crash_only_kill_is_reported_as_weak(tmp_path):
    """A test that merely CALLS the code, asserting nothing about output, observes the
    mutation only by crashing. That is the hollow-but-green state."""
    src, t = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_smoke():
            classify(1).upper()      # crashes if None is returned; asserts nothing
    """ % (tmp_path / "tools"))
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    d = json.loads(r.stdout)
    assert d["weak_kill_count"] >= 1, "a crash-only kill must be flagged weak"


def test_unparseable_reason_is_unknown_not_weak(tmp_path, monkeypatch):
    """A false accusation is worse than a missing signal: an unreadable failure reason
    must NOT be reported as 'this test asserts nothing'.

    Rewritten 2026-08-26. The previous version asserted
    `"unknown" in mc.run_tests.__doc__ or True` -- a tautology that cannot fail, the exact
    shape mc.audit_test_quality flags -- plus an exact-set equality on _ASSERTION_KINDS,
    which pinned the implementation rather than the behaviour and had to be edited to
    change a constant. This drives the real function instead.
    """
    class _Result:
        returncode, stdout, stderr = 1, "totally unparseable output\n", ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Result())
    passed, kind = mc.run_tests([tmp_path / "test_x.py"], timeout=5)
    assert passed is False, "a non-zero return code means the mutant was killed"
    assert kind == "unknown", (
        f"an unreadable failure reason must classify as 'unknown', not a weak kill; got "
        f"{kind!r} -- reporting it as weak accuses a correct test of checking nothing")


def test_pytest_raises_counts_as_an_assertion():
    """`pytest.raises` that does not fire emits `Failed`, which is an assertion about
    behavior, not an incidental crash."""
    assert "Failed" in mc._ASSERTION_KINDS


# --- 4. survivors and the allowlist -----------------------------------------

def test_survivor_fails_the_run(tmp_path):
    src, t = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_nothing(): assert classify(1) is not None
    """ % (tmp_path / "tools"))
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    d = json.loads(r.stdout)
    if d["survived"]:
        assert r.returncode == 2, "a surviving mutant must fail the run"
        assert d["status"] == "survivors"


def test_no_mapped_tests_is_an_error_not_a_pass(tmp_path):
    """A file with no tests must not silently report success — that would make the gate
    trivially satisfiable by deleting tests."""
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "orphan_xyzzy.py"
    src.write_text("def f():\n    return 1\n", encoding="utf-8")
    r = _run([str(src)], cwd=tmp_path)
    assert r.returncode == 1
    assert json.loads(r.stdout)["code"] == "no_tests"


def test_red_baseline_is_an_error_not_a_result(tmp_path):
    """If the suite is already failing, every mutant result is meaningless."""
    src, t = _fixture_pair(tmp_path, """
        def test_broken(): assert False
    """)
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    assert json.loads(r.stdout)["code"] == "baseline_red"


# --- 5. static test audit ---------------------------------------------------

def test_audit_flags_assertion_free_tests(tmp_path):
    t = tmp_path / "test_x.py"
    t.write_text("def test_nothing():\n    x = 1 + 1\n", encoding="utf-8")
    out = mc.audit_test_quality([t])
    assert any(a["test"] == "test_nothing" for a in out["assertion_free"])


def test_audit_does_not_flag_a_real_assertion(tmp_path):
    t = tmp_path / "test_y.py"
    t.write_text("def test_real():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    assert mc.audit_test_quality([t])["assertion_free"] == []


def test_audit_flags_tautologies(tmp_path):
    t = tmp_path / "test_z.py"
    t.write_text("def test_taut():\n    assert True\ndef test_self():\n    x=1\n    assert x == x\n",
                 encoding="utf-8")
    out = mc.audit_test_quality([t])
    whys = {d["test"] for d in out["tautological"]}
    assert {"test_taut", "test_self"} <= whys


def test_audit_counts_pytest_raises_as_an_assertion(tmp_path):
    t = tmp_path / "test_r.py"
    t.write_text("import pytest\ndef test_raises():\n    with pytest.raises(ValueError):\n        raise ValueError()\n",
                 encoding="utf-8")
    assert mc.audit_test_quality([t])["assertion_free"] == []


# --- 6. corruption safety (the 2026-08-19 incident) -------------------------
# The tool was run ON ITSELF. Its own test suite invokes it against a REAL repo file,
# so a mutant that broke the restore logic executed, restored nothing, and left TWO
# bystander files corrupted -- one with a function silently returning None. Caught only
# because the full suite went red afterwards. These lock the fixes.

def test_self_mutation_is_refused():
    """A tool that rewrites live source must never rewrite ITSELF: a mutant of the
    restore logic corrupts whatever its own tests touch."""
    r = _run([str(TOOL)])
    assert r.returncode == 1
    assert json.loads(r.stdout)["code"] == "self_mutation_refused"


def test_stranded_file_is_recovered_on_next_run(tmp_path):
    """Recovery must not depend on the tool having been correct during the crash."""
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    good = "def f():\n    # a comment the mutant would strip\n    return 1\n"
    src.write_text("def f():\n    return None\n", encoding="utf-8")   # simulated mutant
    mc.backup_path(src).write_text(good, encoding="utf-8")            # crash-era backup
    msg = mc.recover_if_stranded(src)
    assert msg and "restored" in msg
    assert src.read_text(encoding="utf-8") == good
    assert not mc.backup_path(src).exists()


def test_recovery_is_a_noop_when_nothing_is_stranded(tmp_path):
    src = tmp_path / "clean.py"
    src.write_text("x = 1\n", encoding="utf-8")
    assert mc.recover_if_stranded(src) is None
    assert src.read_text(encoding="utf-8") == "x = 1\n"


# test_assert_intact_repairs_and_aborts_on_mismatch stood here. assert_intact rewrote the
# target with whatever-is-on-disk ignored, which is the overwrite the restore no longer
# does; the read-back it performed now lives in the restore itself and is pinned by
# test_a_restore_that_does_not_take_is_reported_not_assumed, below.


def test_a_normal_run_leaves_no_backup_residue(tmp_path):
    target, t = _live_tool_copy(tmp_path)
    _run([str(target), "--tests", str(t)], cwd=tmp_path)
    assert not mc.backup_path(target).exists()


# --- 5. crash-safety: a signalled run must not strand a mutated file ---------
#
# THE INCIDENT (2026-08-26). An overnight sweep was stopped mid-run. `finally` does not
# run when the process is SIGTERMed, so four live tools were left MUTATED on disk with
# stranded backups -- among them pipe_write.py with its archive-section test inverted,
# which would have appended a duplicate `## Archived` header to the real job-pipeline.md
# on the next /pipe call. The report written that same night flagged the hazard in prose
# ("an atexit/signal handler would remove this whole failure mode") and the hazard then
# fired a second time, four hours later, on the same run. Prose is not an enforcement
# tier; this test is.

def _slow_fixture(tmp_path):
    """A subject with several mutation points, whose test is slow enough to interrupt."""
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text(
        "def classify(n):\n"
        "    if n > 0:\n"
        "        return 'pos'\n"
        "    if n < 0:\n"
        "        return 'neg'\n"
        "    return 'zero'\n",
        encoding="utf-8")
    t = tmp_path / "test_subject.py"
    t.write_text(textwrap.dedent("""
        import sys, time; sys.path.insert(0, r'%s')
        from subject import classify
        def test_pos():
            time.sleep(1.5)
            assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
        def test_zero(): assert classify(0) == 'zero'
    """ % (tmp_path / "tools")), encoding="utf-8")
    return src, t


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signalled_run_restores_the_target_and_removes_the_backup(tmp_path, sig):
    """SIGTERM does not raise in Python, so `finally` never runs and the target stays
    mutated. The tool must restore it from a signal handler."""
    src, t = _slow_fixture(tmp_path)
    original = src.read_text(encoding="utf-8")

    proc = subprocess.Popen(
        [sys.executable, str(TOOL), str(src), "--tests", str(t)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(tmp_path),
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "MUTATION_REPO_ROOT": str(tmp_path)})

    # Wait until the tool is demonstrably mid-mutation: the file on disk differs from
    # what we wrote. Polling for that exact state is what makes this deterministic.
    deadline = time.time() + 60
    while time.time() < deadline:
        if src.read_text(encoding="utf-8") != original:
            break
        if proc.poll() is not None:
            proc.kill()
            pytest.fail("the run exited before a mutation was ever written to disk")
        time.sleep(0.02)
    else:
        proc.kill()
        pytest.fail("timed out waiting for the tool to mutate the target")

    proc.send_signal(sig)
    try:
        proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        pytest.fail("the tool did not exit after being signalled")

    assert src.read_text(encoding="utf-8") == original, (
        f"target left MUTATED on disk after {sig.name} -- this is the 2026-08-26 "
        "corruption incident")
    assert not mc.backup_path(src).exists(), \
        f"a stranded .mutation_backup was left behind after {sig.name}"


# The end-to-end signal test above proves the target survives, but NOT which layer saved
# it: SystemExit from the handler unwinds through the existing `finally`, so gutting
# _restore_in_flight or the backup unlink leaves it green. Both mutants were generated by
# hand and confirmed to survive. These pin each layer directly.

def test_restore_in_flight_repairs_the_target_and_clears_the_backup(tmp_path):
    src = tmp_path / "s.py"
    original = "x = 1\n"
    # Written through the tool's own writer: the restore replaces only what the tool
    # itself put on disk, so a simulated mutant has to be recorded as one.
    mc._write_owned(src, "x = 999\n")                         # simulated live mutant
    mc.backup_path(src).write_text(original, encoding="utf-8")
    mc._IN_FLIGHT = (src, original)
    try:
        mc._restore_in_flight()
        assert src.read_text(encoding="utf-8") == original, "the target must be repaired"
        assert not mc.backup_path(src).exists(), "the backup must be removed, not stranded"
    finally:
        mc._IN_FLIGHT = None


def test_restore_in_flight_is_idempotent(tmp_path):
    """The `finally` and atexit both call it; a second call must not raise."""
    src = tmp_path / "s.py"
    src.write_text("x = 1\n", encoding="utf-8")
    mc._IN_FLIGHT = (src, "x = 1\n")
    try:
        mc._restore_in_flight()
        mc._restore_in_flight()
        assert src.read_text(encoding="utf-8") == "x = 1\n"
    finally:
        mc._IN_FLIGHT = None


def test_on_signal_restores_before_exiting_with_the_signal_code(tmp_path):
    src = tmp_path / "s.py"
    original = "x = 1\n"
    mc._write_owned(src, "x = 999\n")
    mc.backup_path(src).write_text(original, encoding="utf-8")
    mc._IN_FLIGHT = (src, original)
    try:
        with pytest.raises(SystemExit) as exc:
            mc._on_signal(signal.SIGTERM, None)
        assert exc.value.code == 128 + int(signal.SIGTERM), \
            f"must exit 128+signum, got {exc.value.code}"
        assert src.read_text(encoding="utf-8") == original, \
            "the handler must restore on its own, not rely on `finally` unwinding"
        assert not mc.backup_path(src).exists()
    finally:
        mc._IN_FLIGHT = None


def test_arm_restore_records_the_target_so_a_later_restore_repairs_it(tmp_path):
    """Arming has two halves -- install the handler AND record what to put back. With
    only the first, _restore_in_flight is a no-op and the whole layer is decorative.
    Generated as a mutant (drop the record) and confirmed to survive without this test.
    """
    src = tmp_path / "s.py"
    original = "x = 1\n"
    src.write_text(original, encoding="utf-8")
    mc.backup_path(src).write_text(original, encoding="utf-8")
    before = signal.getsignal(signal.SIGTERM)
    try:
        mc.arm_restore(src, original)
        mc.write_mutant(src, original, "x = 999\n")       # the run mutates the target
        mc._restore_in_flight()
        assert src.read_text(encoding="utf-8") == original, \
            "arm_restore did not record the target, so the restore had nothing to put back"
    finally:
        signal.signal(signal.SIGTERM, before)
        mc._IN_FLIGHT = None


def test_arm_restore_installs_a_handler_for_sigterm(tmp_path):
    """SIGTERM is the one `finally` cannot cover. Default disposition means no cover."""
    src = tmp_path / "s.py"
    src.write_text("x = 1\n", encoding="utf-8")
    before = signal.getsignal(signal.SIGTERM)
    try:
        mc.arm_restore(src, "x = 1\n")
        assert signal.getsignal(signal.SIGTERM) is mc._on_signal, \
            "SIGTERM must be handled, not left at its default disposition"
    finally:
        signal.signal(signal.SIGTERM, before)
        mc._IN_FLIGHT = None


# --- 6. the weak-kill classifier must not misfile bare asserts ---------------
#
# THE DEFECT (found 2026-08-26). weak_kill_count was measuring pytest's RENDERING, not
# whether a test asserted. Under `--tb=line` pytest prefixes "AssertionError:" only when
# it generates a multi-line explanation -- string diffs get it, simple scalar comparisons
# do not. So `assert got == 2` renders as "test.py:3: assert 1 == 2", the regex captures
# the token `assert`, which was absent from _ASSERTION_KINDS, and an ordinary assertion
# kill was filed as a crash.
#
# It is conditional on the compared TYPE, which is worse than a uniform bug: the metric is
# noisy in a way that tracks the data a tool happens to handle rather than test quality,
# so weak_kill_count is not comparable between an int-heavy and a string-heavy tool. The
# earlier write-up called it systematic; it is not, and a string-comparing fixture cannot
# reproduce it at all. That is why this fixture compares INTEGERS.

def _int_fixture(tmp_path, test_body):
    """Subject returning ints, so pytest renders bare asserts WITHOUT 'AssertionError:'."""
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text("def score(n):\n    if n > 0:\n        return 2\n    return 1\n",
                   encoding="utf-8")
    t = tmp_path / "test_subject.py"
    t.write_text(textwrap.dedent(test_body), encoding="utf-8")
    return src, t


def test_a_bare_scalar_assert_is_an_assertion_kill_not_a_crash(tmp_path):
    """`assert got == 2` with no message is idiomatic pytest. It must not be filed as a
    crash kill merely because pytest renders it without an exception name."""
    src, t = _int_fixture(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import score
        def test_pos(): assert score(1) == 2
        def test_neg(): assert score(-1) == 1
    """ % (tmp_path / "tools"))
    d = json.loads(_run([str(src), "--tests", str(t)], cwd=tmp_path).stdout)
    assert d["killed"] >= 1, "the mutants must actually die first, or this proves nothing"
    assert d["weak_kill_count"] == 0, (
        "a bare scalar `assert` was misfiled as a crash kill; weak kills reported: "
        f"{d['weak_kills']}")


def test_a_genuine_crash_kill_is_still_reported_as_weak(tmp_path):
    """The fix must not go the other way and call every kill an assertion. A test that
    only CALLS the code, asserting nothing, observes the mutation solely by crashing."""
    src, t = _int_fixture(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import score
        def test_smoke():
            score(1).bit_length()     # AttributeError if None; asserts nothing
    """ % (tmp_path / "tools"))
    d = json.loads(_run([str(src), "--tests", str(t)], cwd=tmp_path).stdout)
    assert d["weak_kill_count"] >= 1, \
        "a crash-only kill must still be flagged weak, or the metric is inverted"


# --- 6. a refusal is not a failure ------------------------------------------

def test_a_conftest_refusal_is_not_reported_as_an_isolation_failure(tmp_path):
    """THE INCIDENT (2026-08-26). One tool hit the sweep's timeout, was SIGKILLed, and
    left a stranded .mutation_backup. tests/conftest.py then refused to run (exit 3) for
    every later --isolation check, and all 41 were recorded as `isolation_failed` -- a
    false accusation against 41 innocent test files, indistinguishable in the report from
    a real suite-ordering defect. The main mutation runs were exempt because they carry
    MUTATION_CHECK_ACTIVE; the isolation subprocess does not, which is the whole asymmetry.

    Unmeasured and failing must not render the same. Exit 3 means `I refused to look`.
    """
    target, t = _live_tool_copy(tmp_path)
    # a SIBLING's wreckage, not this tool's: recover_if_stranded only restores its own
    other = tmp_path / "tools" / "other.py"
    other.write_text("X = 1\n", encoding="utf-8")
    # Planted through the SHARED backup_path, not beside the target: backups moved to a
    # cache store outside the working tree on 2026-09-01 (iCloud was making conflict
    # copies of a file rewritten dozens of times per second). Writing it here by hand
    # would put it where nothing looks, and the refusal would never fire.
    import os as _os
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / "tools"))
    import conftest_guard as _g
    # Isolate the store: without this the backup lands in the developer's real
    # ~/Library/Caches store and lingers until its tmp source is rotated away.
    _os.environ["MUTATION_BACKUP_DIR"] = str(tmp_path / "_bakstore")
    _bak = _g.backup_path(other)
    _bak.parent.mkdir(parents=True, exist_ok=True)
    _bak.write_text("X = 1\n", encoding="utf-8")

    # _run copies os.environ, so the MUTATION_BACKUP_DIR set above reaches the subprocess.
    r = _run([str(target), "--tests", str(t), "--isolation", "--json"], cwd=tmp_path)
    d = json.loads(r.stdout)

    assert d["isolation_failures"] == [], \
        "a refusal must never be filed as a failing test file"
    assert d.get("isolation_refused"), "the refusal must be recorded, not dropped"
    assert d["status"] == "isolation_unmeasured", \
        "unmeasured is its own status; it must not read as either clean or failed"
    # C3 (ready-by-morning design R2): a file never run alone fails the run.
    assert r.returncode == 2, "a refused isolation pass must not exit 0"


def test_a_genuine_isolation_failure_is_still_reported(tmp_path):
    """The other direction: the refusal carve-out must not swallow real failures.

    A real ordering dependency needs TWO files -- one that only passes because a sibling
    ran first in the same process. A single file that fails alone also fails in the
    baseline, which aborts the run before isolation is ever reached (my first attempt at
    this test did exactly that and proved nothing).
    """
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text("def f(n):\n    if n > 0:\n        return 'pos'\n    return 'neg'\n",
                   encoding="utf-8")
    setup = tmp_path / "test_0_setup.py"
    # The setup file imports the target (unused) so the positive control sees it run;
    # it is not a source reader, so it does not take --allow-source-only (Fable S1 r1 F2).
    setup.write_text(
        "import builtins, sys; sys.path.insert(0, r'%s')\n"
        "import subject  # noqa: F401\n"
        "def test_sets_process_state(): builtins._SWEPT_MARK = 1\n" % (tmp_path / "tools"),
        encoding="utf-8")
    dep = tmp_path / "test_1_dep.py"
    dep.write_text(
        "import builtins, sys; sys.path.insert(0, r'%s')\n"
        "from subject import f\n"
        "def test_needs_the_neighbour():\n"
        "    assert getattr(builtins, '_SWEPT_MARK', None) == 1\n"
        "    assert f(1) == 'pos'\n" % (tmp_path / "tools"), encoding="utf-8")

    r = _run([str(src), "--tests", str(setup), str(dep), "--isolation", "--json"],
             cwd=tmp_path)
    d = json.loads(r.stdout)
    assert str(dep) in d["isolation_failures"], \
        "a test file that genuinely fails alone must still be named"
    assert d["status"] == "isolation_failed"
    assert not d.get("isolation_refused"), "nothing refused here; only a real failure"
    assert r.returncode == 2, "a file that fails alone fails the run"


class TestBytecodeCachingCannotFakeAKill:
    """Origin 2026-08-31. mutation_check rewrites the target dozens of times per second;
    CPython invalidates a cached .pyc by (mtime, size), and mtime has coarse granularity,
    so a later mutant could be executed as EARLIER bytecode. Measured on
    ~/.claude/skills/ss/scripts/ss_route_conversation.py: a NEGATE_CMP mutant that
    survives by hand 3 of 3 was reported KILLED in 5 of 6 tool runs. The first run after
    clearing __pycache__ was correct (54/3); runs 2 and 3 reported 55/2.

    A FALSE KILL is the worst defect this tool can have. A false survivor sends someone
    to write a test they may not need; a false kill certifies that a suite protects a
    behavior it does not, which is the exact claim the 'green test is not evidence' Hard
    Rule uses this tool to justify. Every subprocess this tool spawns must therefore run
    with bytecode writing disabled."""

    def test_run_tests_disables_bytecode_writing(self, monkeypatch, tmp_path):
        # Spies on Popen, not run: run_tests switched to subprocess.Popen on 2026-09-06
        # so a timeout can kill the whole PROCESS GROUP rather than just pytest, which
        # was orphaning grandchildren. This test patched subprocess.run and went green-
        # by-vacuity for exactly one commit -- the spy never fired, so `seen` stayed
        # empty and the assertion below was the only thing that caught it.
        import mutation_check as mc
        seen = {}

        class _FakePopen:
            returncode = 0
            pid = -1

            def __init__(self, cmd, **kw):
                seen.update(kw.get("env") or {})

            def communicate(self, timeout=None):
                return "", ""

        monkeypatch.setattr(mc.subprocess, "Popen", _FakePopen)
        mc.run_tests([tmp_path / "test_x.py"], timeout=5)
        assert seen.get("PYTHONDONTWRITEBYTECODE") == "1", (
            "run_tests spawns pytest without PYTHONDONTWRITEBYTECODE=1, so a stale .pyc "
            "can make a surviving mutant report as killed"
        )

    def test_every_pytest_subprocess_disables_bytecode_writing(self, monkeypatch, tmp_path):
        """Behavioural, NOT a source grep. The first version of this test searched the
        isolation block's SOURCE TEXT for the env var name and passed even with the
        `env=` kwarg deleted -- because the explanatory comment above the call contains
        the same string. Asserting on a comment is not asserting on behavior; the mutant
        that removed the real kwarg survived it. This version drives the actual code path
        with the tool's one process launcher patched, so only a real env can satisfy it."""
        import ast
        import mutation_check as mc
        envs = []

        class _R:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd, env=None, timeout=None, cwd=None, **_):
            envs.append(env or {})
            return _R()

        target = tmp_path / "sample.py"
        target.write_text("def f(x):\n    if x > 1:\n        return 1\n    return 0\n",
                          encoding="utf-8")
        tests = tmp_path / "test_sample.py"
        tests.write_text("def test_ok():\n    assert True\n", encoding="utf-8")

        # Every pytest the tool starts goes through _run_reaping_descendants since
        # 2026-10-06 (the isolation pass used a bare subprocess.run with no timeout until
        # then), so this now sees the baseline, the mutant runs AND the isolation runs.
        monkeypatch.setattr(mc, "_run_reaping_descendants", fake_run)
        monkeypatch.setattr(mc, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mc.sys, "argv",
                            ["mutation_check.py", str(target),
                             "--tests", str(tests), "--isolation", "--json"])
        try:
            mc.main()
        except SystemExit:
            pass

        assert envs, "no pytest subprocess was spawned"
        missing = [i for i, e in enumerate(envs)
                   if e.get("PYTHONDONTWRITEBYTECODE") != "1"]
        assert not missing, (
            f"{len(missing)} of {len(envs)} pytest subprocesses ran without "
            f"PYTHONDONTWRITEBYTECODE=1; a stale .pyc can then fake a kill"
        )


class TestMapTestsIgnoresProse:
    """Origin 2026-08-31. map_tests selected test files with a bare substring scan of the
    whole file (`if stem in text`) - no word boundary, comments and docstrings included.

    Measured consequence on tools/todo_write.py: 15 files selected instead of the 6 real
    test_todo_write_*.py files, 56s per run instead of 2s. At 541 mutants that is 8.4h
    against the sweep's 5h cap, so the tool came back UNAUDITED_TIMEOUT - unmeasured, and
    the report says plainly that unmeasured is not clean.

    The three expensive extras named sample_tool only in prose. The sharpest was
    test_mutation_check.py, whose match was `personal_sample_tool` - a DIFFERENT tool whose
    name merely contains this one - inside a comment listing launchd jobs.

    Corpus-wide at the time: at least 16% of the 302 mapped selections were prose-only.
    """

    def _mod(self, tmp_path, body, name="test_x.py"):
        tests = tmp_path / "tests" / "scripts"
        tests.mkdir(parents=True, exist_ok=True)
        (tests / name).write_text(body, encoding="utf-8")
        tools = tmp_path / "tools"
        tools.mkdir(exist_ok=True)
        target = tools / "sample_tool.py"
        target.write_text("def f():\n    return 1\n", encoding="utf-8")
        return target, tests / name

    def _mapped(self, tmp_path, body):
        import mutation_check as mc
        target, _ = self._mod(tmp_path, body)
        return {p.name for p in mc.map_tests(target, repo_root=tmp_path)}

    def test_mention_in_a_comment_does_not_select_the_file(self, tmp_path):
        assert self._mapped(tmp_path, "# sample_tool.py sync does a thing\ndef test_a():\n    assert True\n") == set()

    def test_mention_in_a_module_docstring_does_not_select_the_file(self, tmp_path):
        assert self._mapped(tmp_path, '"""Explains how sample_tool.py behaves."""\ndef test_a():\n    assert True\n') == set()

    def test_mention_in_a_function_docstring_does_not_select_the_file(self, tmp_path):
        assert self._mapped(tmp_path, 'def test_a():\n    """sample_tool.py sync is why."""\n    assert True\n') == set()

    def test_a_longer_tool_name_that_CONTAINS_this_one_does_not_select(self, tmp_path):
        """The exact match that pulled a 20s subprocess suite into sample_tool's set 541
        times: `personal_sample_tool` contains `sample_tool`. Word boundaries, not substrings."""
        assert self._mapped(tmp_path, "import personal_sample_tool\ndef test_a():\n    assert personal_sample_tool\n") == set()

    def test_a_real_import_still_selects(self, tmp_path):
        assert self._mapped(tmp_path, "import sample_tool\ndef test_a():\n    assert sample_tool\n") == {"test_x.py"}

    def test_from_import_still_selects(self, tmp_path):
        assert self._mapped(tmp_path, "from sample_tool import main\ndef test_a():\n    assert main\n") == {"test_x.py"}

    def test_a_string_literal_naming_the_file_still_selects(self, tmp_path):
        """Many tests shell out rather than import: subprocess.run([... 'tools/sample_tool.py']).
        Dropping those would silently un-cover every CLI-invoked tool, turning real kills
        into survivors - the failure this fix must not cause."""
        assert self._mapped(tmp_path, "import subprocess\ndef test_a():\n    subprocess.run(['python3', 'tools/sample_tool.py', 'add'])\n") == {"test_x.py"}

    def test_importlib_by_name_still_selects(self, tmp_path):
        assert self._mapped(tmp_path, "import importlib\ndef test_a():\n    importlib.import_module('sample_tool')\n") == {"test_x.py"}

    def test_a_function_name_alone_does_not_select(self, tmp_path):
        """A test FUNCTION named after the tool, in a file that neither imports it nor
        names its path, cannot kill one of its mutants - killing requires actually running
        the code. The authoring signal that does count is the FILE name, below."""
        assert self._mapped(tmp_path, "def test_sample_tool_roundtrip():\n    assert True\n") == set()

    def test_the_split_suite_filename_convention_still_selects(self, tmp_path):
        """This repo splits a tool's suite across test_<stem>_<aspect>.py - sample_tool has
        six (guard, misfiled, roundtrip, sync, update, withdraw). Selection is by filename
        prefix, so they are chosen regardless of content."""
        import mutation_check as mc
        target, _ = self._mod(tmp_path, "def test_a():\n    assert True\n",
                              name="test_sample_tool_roundtrip.py")
        assert {p.name for p in mc.map_tests(target, repo_root=tmp_path)} == {"test_sample_tool_roundtrip.py"}

    def test_a_longer_tools_split_suite_is_NOT_selected(self, tmp_path):
        """The prefix is anchored: test_personal_sample_tool_*.py belongs to a different
        tool and must not be pulled into this one's set."""
        import mutation_check as mc
        target, _ = self._mod(tmp_path, "def test_a():\n    assert True\n",
                              name="test_personal_sample_tool_sync.py")
        assert {p.name for p in mc.map_tests(target, repo_root=tmp_path)} == set()

    def test_an_unparseable_test_file_FAILS_OPEN_and_is_still_selected(self, tmp_path):
        """A file we cannot parse must be included, not excluded. Excluding it would drop
        real coverage and inflate survivors; including it only costs runtime. When the
        analysis is uncertain, err toward measuring more."""
        assert self._mapped(tmp_path, "def test_a(:\n  sample_tool\n") == {"test_x.py"}

    def test_the_directly_named_test_file_is_always_selected(self, tmp_path):
        """tests/scripts/test_<stem>.py is selected by NAME and must not depend on content."""
        import mutation_check as mc
        target, _ = self._mod(tmp_path, "def test_a():\n    assert True\n",
                              name="test_sample_tool.py")
        assert {p.name for p in mc.map_tests(target, repo_root=tmp_path)} == {"test_sample_tool.py"}


class TestIndirectCoverageIsKept:
    """The tightening of map_tests must drop PROSE, never real coverage. A test can
    exercise a target without naming it, by importing a module that imports it."""

    def _tree(self, tmp_path):
        tools = tmp_path / "tools"
        tools.mkdir(parents=True, exist_ok=True)
        (tools / "leaf.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (tools / "middle.py").write_text("import leaf\ndef g():\n    return leaf.f()\n",
                                         encoding="utf-8")
        tests = tmp_path / "tests" / "scripts"
        tests.mkdir(parents=True, exist_ok=True)
        return tools, tests

    def test_a_test_that_only_imports_the_IMPORTER_still_covers_the_target(self, tmp_path):
        """test imports middle; middle imports leaf. Mutating leaf can fail this test, so
        it is real coverage and must stay selected even though it never says 'leaf'."""
        import mutation_check as mc
        tools, tests = self._tree(tmp_path)
        (tests / "test_middle.py").write_text(
            "import middle\ndef test_g():\n    assert middle.g() == 1\n", encoding="utf-8")
        got = {p.name for p in mc.map_tests(tools / "leaf.py", repo_root=tmp_path)}
        assert "test_middle.py" in got

    def test_an_unrelated_test_is_still_not_selected(self, tmp_path):
        """The transitive rule must not become 'select everything'."""
        import mutation_check as mc
        tools, tests = self._tree(tmp_path)
        (tests / "test_other.py").write_text(
            "def test_x():\n    assert True\n", encoding="utf-8")
        got = {p.name for p in mc.map_tests(tools / "leaf.py", repo_root=tmp_path)}
        assert "test_other.py" not in got

    def test_prose_about_the_importer_still_does_not_select(self, tmp_path):
        """Indirect coverage counts only through CODE. A comment naming the importer is
        still prose and still worthless for killing a mutant."""
        import mutation_check as mc
        tools, tests = self._tree(tmp_path)
        (tests / "test_prosey.py").write_text(
            "# middle.py explains how leaf works\ndef test_x():\n    assert True\n",
            encoding="utf-8")
        got = {p.name for p in mc.map_tests(tools / "leaf.py", repo_root=tmp_path)}
        assert "test_prosey.py" not in got

    def test_an_import_cycle_terminates(self, tmp_path):
        """covering_names runs to a fixpoint; a cycle must not hang it."""
        import mutation_check as mc
        tools, tests = self._tree(tmp_path)
        (tools / "a.py").write_text("import b\n", encoding="utf-8")
        (tools / "b.py").write_text("import a\nimport leaf\n", encoding="utf-8")
        names = mc.covering_names("leaf", tools)
        assert {"leaf", "middle", "b", "a"} <= names


# ---------------------------------------------------------------------------
# Property 5: a timeout must reap DESCENDANTS, not just the direct child.
#
# subprocess.run's timeout SIGKILLs only the process it started. pytest is that
# process; the tools it exercises spawn their own. Those grandchildren survive,
# reparent to launchd, and run forever. Observed 2026-09-06: a sweep left
# check_prep_doc.py at 98.8% CPU for 36 minutes, still going after the sweep exited.
# ---------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_death(pid: int, seconds: float = 8.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def _spawner(tmp_path, pidfile):
    """A script that starts a long-lived grandchild, records its pid, then hangs."""
    s = tmp_path / "spawner.py"
    s.write_text(textwrap.dedent(f"""
        import subprocess, sys, time
        gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pidfile)!r}, "w").write(str(gc.pid))
        time.sleep(600)
    """), encoding="utf-8")
    return s


def _read_pid(pidfile, seconds: float = 10.0) -> int:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if pidfile.exists():
            txt = pidfile.read_text(encoding="utf-8").strip()
            if txt:
                return int(txt)
        time.sleep(0.05)
    raise AssertionError("spawner never recorded a grandchild pid")


def test_timeout_reaps_the_whole_process_group(tmp_path):
    """The fix. A hung mutant's grandchildren must not outlive the timeout."""
    pidfile = tmp_path / "gc.pid"
    script = _spawner(tmp_path, pidfile)
    with pytest.raises(subprocess.TimeoutExpired):
        mc._run_reaping_descendants([sys.executable, str(script)], dict(os.environ), 3)
    gc_pid = _read_pid(pidfile)
    assert _wait_for_death(gc_pid), (
        f"grandchild {gc_pid} survived the timeout -- it will reparent to launchd and "
        f"hold a core until the machine is rebooted")


def test_plain_subprocess_run_would_leak_it(tmp_path):
    """Positive control. Without the group kill the grandchild DOES survive.

    Without this, a green test above could mean the grandchild simply exited on its
    own and the reaping was never exercised.
    """
    pidfile = tmp_path / "gc.pid"
    script = _spawner(tmp_path, pidfile)
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run([sys.executable, str(script)], capture_output=True,
                       text=True, timeout=3)
    gc_pid = _read_pid(pidfile)
    try:
        assert _pid_alive(gc_pid), (
            "the control did not reproduce the leak, so the test above proves nothing")
    finally:
        try:
            os.kill(gc_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


# ---------------------------------------------------------------------------
# Property 6: two mutation runs must never own the tree at once.
#
# 2026-09-06: no lock existed. A second Claude Code session ran mutation_check
# against a live sweep three times in one evening -- one spurious baseline_red on
# an unrelated tool, and two suite refusals that read like corruption.
# ---------------------------------------------------------------------------

_ACQUIRE_SRC = """
import sys; sys.path.insert(0, {tools!r})
import mutation_check as mc
ok, holder = mc.acquire_run_lock()
print("OK" if ok else "REFUSED", holder, flush=True)
"""


def _acquire_in_subprocess(tmp_dir, extra_env=None, hold_seconds=0):
    """Spawn a process that takes the run lock.

    Isolation is by ENV, not by argument: the lock path is derived from REPO_ROOT and
    lives under backup_dir(), so pointing both at tmp_dir gives each test its own lock
    and keeps the real one untouched.
    """
    src = _ACQUIRE_SRC.format(tools=str(REPO_ROOT / "tools"))
    if hold_seconds:
        src += f"\nimport time; time.sleep({hold_seconds})\n"
    env = {**os.environ}
    env.pop(mc.SWEEP_ENV, None)
    env["MUTATION_REPO_ROOT"] = str(tmp_dir)
    env["MUTATION_BACKUP_DIR"] = str(tmp_dir)
    env.update(extra_env or {})
    return subprocess.Popen([sys.executable, "-c", src], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env,
                            cwd=str(REPO_ROOT))


def test_a_second_run_is_refused_while_the_first_holds_the_lock(tmp_path):
    holder = _acquire_in_subprocess(tmp_path, hold_seconds=20)
    try:
        # wait until the holder has actually taken it
        deadline = time.time() + 10
        while time.time() < deadline:
            line = holder.stdout.readline()
            if line.startswith("OK"):
                break
        else:
            raise AssertionError("holder never acquired the lock")
        second = _acquire_in_subprocess(tmp_path)
        out, _ = second.communicate(timeout=20)
        assert out.startswith("REFUSED"), f"second run was NOT refused: {out!r}"
        assert "pid=" in out, "refusal must name the holder so it can be found"
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_a_sweep_child_passes_through_the_lock(tmp_path):
    """The sweep holds the lock and spawns mutation_check per tool. If those children
    queued for it the sweep would deadlock against itself and measure nothing."""
    holder = _acquire_in_subprocess(tmp_path, hold_seconds=20)
    try:
        deadline = time.time() + 10
        while time.time() < deadline:
            if holder.stdout.readline().startswith("OK"):
                break
        child = _acquire_in_subprocess(tmp_path, extra_env={mc.SWEEP_ENV: "1"})
        out, _ = child.communicate(timeout=20)
        assert out.startswith("OK"), f"sweep child was blocked by its parent's lock: {out!r}"
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_the_lock_dies_with_its_holder(tmp_path):
    """flock, not a pidfile. THE reason for the choice.

    A pidfile would have survived the 2026-09-05 power-cycle and blocked every later
    sweep until someone deleted it by hand -- trading a concurrency bug for a stale-lock
    bug that fails closed on a machine nobody has looked at yet.
    """
    holder = _acquire_in_subprocess(tmp_path, hold_seconds=60)
    deadline = time.time() + 10
    while time.time() < deadline:
        if holder.stdout.readline().startswith("OK"):
            break
    else:
        raise AssertionError("holder never acquired the lock")

    os.kill(holder.pid, signal.SIGKILL)     # no cleanup path runs
    holder.wait(timeout=10)

    after = _acquire_in_subprocess(tmp_path)
    out, _ = after.communicate(timeout=20)
    assert out.startswith("OK"), (
        f"lock survived SIGKILL of its holder -- a crash now wedges every future run: {out!r}")


# --- baseline_red must carry its evidence ------------------------------------
#
# WHY THIS EXISTS (2026-09-14). A sweep reported `baseline_red` on the same tools for
# seven consecutive nights. The verdict was correct every time and completely
# unactionable: the JSON said only "mapped tests fail on unmutated source", naming neither
# the failing test nor the reason. Six nights of logs could not be read, and the actual
# cause (launchd PATH resolving `python3` to system 3.9) was found only by reproducing the
# run by hand under a synthesised launchd environment. A check that reports THAT without
# WHY costs more than it saves.

def test_run_tests_fills_a_details_dict_with_the_failing_test_and_output(monkeypatch, tmp_path):
    """run_tests must expose pytest's output to a caller that asks for it."""
    out = ("FAILED tests/scripts/test_thing.py::test_a_representative_hook_runs_end_to_end\n"
           "E   TypeError: unsupported operand type(s) for |\n"
           "1 failed, 350 passed\n")

    class _Result:
        returncode, stdout, stderr = 1, out, ""

    # Patch the seam run_tests actually uses. It moved to subprocess.Popen on 2026-09-06
    # via _run_reaping_descendants, so patching subprocess.run silently does nothing and
    # the test would exercise a real pytest run against a non-existent file instead.
    monkeypatch.setattr(mc, "_run_reaping_descendants", lambda *a, **k: _Result())
    details = {}
    passed, kind = mc.run_tests([tmp_path / "test_x.py"], timeout=5, details=details)
    assert passed is False
    assert "test_a_representative_hook_runs_end_to_end" in " ".join(details["failed"]), (
        "the failing test node id must be extracted into details['failed'] -- naming the "
        f"test is the whole point of the change; got {details.get('failed')!r}")
    assert "TypeError" in details["output"], (
        "details['output'] must carry pytest's own text so the reason is readable without "
        "reproducing the run by hand")


def test_run_tests_details_is_optional_and_default_contract_is_unchanged(monkeypatch, tmp_path):
    """Existing callers pass no `details` and must keep getting a plain 2-tuple."""
    class _Result:
        returncode, stdout, stderr = 1, "1 failed\nE   AssertionError: x\n", ""

    monkeypatch.setattr(mc, "_run_reaping_descendants", lambda *a, **k: _Result())
    result = mc.run_tests([tmp_path / "test_x.py"], timeout=5)
    assert isinstance(result, tuple) and len(result) == 2, (
        f"run_tests must still return exactly (passed, kind) when no details dict is "
        f"passed -- changing the arity would break every existing caller; got {result!r}")


def test_a_timeout_is_flagged_as_a_timeout_and_not_as_a_failing_suite(monkeypatch, tmp_path):
    """The timeout branch must set details['timed_out'] True.

    This is the whole point of the 2026-09-14 change and it was NOT pinned when the change
    shipped: flipping `timed_out=True` to `timed_out=False` in run_tests left all 56 tests
    green. main() reads exactly this flag to choose `baseline_timeout` over `baseline_red`,
    so a mutant here silently collapses the two verdicts back together and the operator is
    told to fix failing tests that are not failing. Measured on inbox_lock, whose 20 mapped
    files take ~340s against DEFAULT_TIMEOUT = 300.
    """
    def _boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd=["pytest"], timeout=5)

    monkeypatch.setattr(mc, "_run_reaping_descendants", _boom)
    details = {}
    passed, kind = mc.run_tests([tmp_path / "test_x.py"], timeout=5, details=details)

    assert passed is False
    assert kind == "timeout", f"kill_kind must be 'timeout', got {kind!r}"
    assert details["timed_out"] is True, (
        "details['timed_out'] must be True when the run exceeded its budget -- main() "
        "branches on this to emit baseline_timeout instead of baseline_red, and those "
        f"demand different fixes; got {details.get('timed_out')!r}")
    assert details["failed"] == [], (
        "a timeout produces no pytest output, so there are no failing node ids to report; "
        f"got {details.get('failed')!r}")
    assert "TIMEOUT" in details["output"] or "timeout" in details["output"], (
        "the output must say plainly that this was a timeout rather than a red suite")


# =============================================================================
# 2026-10-06: a pure mutant count, and a test-file parse that is paid once.
#
# `mutation_sweep --targets` asked "how many mutants does this tool have" by starting
# `mutation_check.py <tool> --list` once per tool. `--list` shares main()'s prologue, so
# each child took the tree lock, pruned, ran stranded-file recovery and wrote a backup of
# a real tool before answering. Two tests of the sweep run that scan on the real repo;
# every tool that maps their file inherited a 430s baseline against the 300s budget and
# was never measured, and a child killed at the timeout stranded its backup. The count
# below is the same number with none of the side effects.
# =============================================================================

def _tiny_repo(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    tool = tmp_path / "tools" / "sample_tool.py"
    tool.write_text("def f(x):\n    if x > 1:\n        return True\n    return False\n",
                    encoding="utf-8")
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import sample_tool\n\n\ndef test_f():\n    assert sample_tool.f(2) is True\n",
        encoding="utf-8")
    return tool


def test_count_mutants_agrees_with_what_list_reports(tmp_path):
    """Two answers to one question would let the target list and the engine disagree."""
    tool = _tiny_repo(tmp_path)
    listed = json.loads(_run([str(tool), "--list"], cwd=tmp_path).stdout)["mutants"]
    assert mc.count_mutants(tool) == listed
    assert listed > 0


def test_count_mutants_writes_no_backup(tmp_path, monkeypatch):
    """The whole point: counting must not touch the store a live run restores from."""
    tool = _tiny_repo(tmp_path)
    store = tmp_path / "store"
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    before = tool.read_bytes()
    mc.count_mutants(tool)
    assert not store.exists() or list(store.iterdir()) == []
    assert tool.read_bytes() == before


def test_count_mutants_leaves_a_stranded_backup_alone(tmp_path, monkeypatch):
    """Recovery belongs to a RUN. A count that "recovers" deletes a live run's backup."""
    tool = _tiny_repo(tmp_path)
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    bak = mc.backup_path(tool)
    bak.parent.mkdir(parents=True)
    bak.write_text("the unmutated original a live run is holding", encoding="utf-8")
    mc.count_mutants(tool)
    assert bak.read_text(encoding="utf-8") == "the unmutated original a live run is holding"


def test_count_mutants_refuses_the_engine_itself():
    with pytest.raises(mc.SelfMutationRefused):
        mc.count_mutants(TOOL)


def test_count_mutants_raises_on_source_that_will_not_parse(tmp_path):
    """An unparseable tool is an engine error for the caller to record, never a zero."""
    tool = _tiny_repo(tmp_path)
    tool.write_text("def broken(:\n    return\n", encoding="utf-8")
    with pytest.raises(SyntaxError):
        mc.count_mutants(tool)


def test_mapping_parses_each_test_file_once_not_once_per_tool(tmp_path, monkeypatch):
    """Mapping N tools must not re-parse every test file N times.

    Measured 2026-10-05 on the real repo: 222 test files x 184 tools, 86s to map the
    corpus, against 0.43s to parse every test file once. That per-tool re-parse was half
    the cost of the scan that kept four tools unmeasured.
    """
    import ast as _ast
    import uuid
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    tools = []
    for name in ("alpha_tool", "beta_tool", "gamma_tool"):
        tool = tmp_path / "tools" / f"{name}.py"
        tool.write_text("x = 1\n", encoding="utf-8")
        tools.append(tool)
        # A unique literal per file, so nothing an earlier test parsed can stand in for it.
        (tmp_path / "tests" / "scripts" / f"test_{name}.py").write_text(
            f"import {name}\nTAG = '{uuid.uuid4()}'\n\n\ndef test_a():\n    assert {name}.x == 1\n",
            encoding="utf-8")

    parsed = []
    real_parse = _ast.parse

    def counting(source, *a, **k):
        parsed.append(1)
        return real_parse(source, *a, **k)

    monkeypatch.setattr(mc.ast, "parse", counting)
    mapped = [{p.name for p in mc.map_tests(t, repo_root=tmp_path)} for t in tools]
    assert mapped == [{"test_alpha_tool.py"}, {"test_beta_tool.py"}, {"test_gamma_tool.py"}]
    assert len(parsed) == 3, f"3 test files mapped for 3 tools cost {len(parsed)} parses"


def test_an_edited_test_file_is_mapped_from_its_new_content(tmp_path):
    """The parse is remembered by CONTENT. Remembering it by path would freeze a mapping
    at whatever the file said the first time, and the sweep would grade a tool against
    tests that no longer mention it."""
    tool = _tiny_repo(tmp_path)
    other = tmp_path / "tests" / "scripts" / "test_elsewhere.py"
    other.write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    assert "test_elsewhere.py" not in {p.name for p in mc.map_tests(tool, repo_root=tmp_path)}
    other.write_text("import sample_tool\n\n\ndef test_a():\n    assert sample_tool.f(0) is False\n",
                     encoding="utf-8")
    assert "test_elsewhere.py" in {p.name for p in mc.map_tests(tool, repo_root=tmp_path)}


def test_every_child_of_a_run_is_told_the_tree_lock_is_already_held(tmp_path):
    """A run holds the tree lock for its whole life, so anything its tests start that
    asks for that lock must be let through, in the mutant runs AND in the isolation pass.

    Found 2026-10-06, twice in one morning. `mutation_sweep --targets` began taking the
    lock, and one of the sweep's tests starts a real `--targets`. Run under the nightly
    sweep that child inherits MUTATION_SWEEP_ACTIVE and passes. Run under a DIRECT
    `mutation_check.py tools/mutation_sweep.py` nothing told it the lock was its own
    ancestor's: the baseline went red in 15s, and after that was patched the isolation
    pass failed the same way, because that pass builds its own environment. One signal,
    set by the holder for every child it starts, instead of a special case per caller.

    It is a NARROW signal. It is not MUTATION_SWEEP_ACTIVE, which makes acquire_run_lock
    itself return success and would hand every test process the right to start a second
    mutation of the real tree unlocked (cross-model finding, same day). Only read-only
    callers honour this one.
    """
    tool = _tiny_repo(tmp_path)
    seen = tmp_path / "seen.log"
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import os\nimport sample_tool\n\n\ndef test_f():\n"
        f"    open({str(seen)!r}, 'a').write((os.environ.get('MUTATION_TREE_LOCK_HELD') or 'UNSET') + '\\n')\n"
        "    assert sample_tool.f(2) is True\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    r = _run([str(tool), "--isolation", "--json"], cwd=tmp_path)
    result = json.loads(r.stdout)
    assert result.get("isolation_failures") == [], result
    values = seen.read_text(encoding="utf-8").split()
    assert len(values) >= 3, "expected the baseline, at least one mutant run and the isolation run"
    assert set(values) == {"1"}, f"a child ran without being told the lock was held: {values}"


def test_the_lock_held_signal_does_not_open_the_tree_lock_itself(tmp_path, monkeypatch):
    """Telling a child "your ancestor holds the lock" must not let it ACQUIRE the lock.

    acquire_run_lock is what a mutating run calls. If this signal satisfied it, any test
    a run executes could start a second mutation of the same tree with no lock at all.
    """
    monkeypatch.delenv("MUTATION_SWEEP_ACTIVE", raising=False)
    monkeypatch.setenv(mc.LOCK_HELD_ENV, "1")
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time; sys.path.insert(0, %r); import mutation_check as m; "
         "print(m.acquire_run_lock()[0], flush=True); time.sleep(30)" % str(REPO_ROOT / "tools")],
        stdout=subprocess.PIPE, text=True,
        env={k: v for k, v in os.environ.items()
             if k not in ("MUTATION_SWEEP_ACTIVE", mc.LOCK_HELD_ENV)})
    try:
        assert holder.stdout.readline().strip() == "True"
        acquired, _ = mc.acquire_run_lock()
        assert acquired is False, "the narrow signal opened the mutating lock"
    finally:
        holder.kill()
        holder.wait()
        mc.release_run_lock()


# --- 2026-10-06: --list reads; the isolation pass is bounded ------------------

def test_list_does_not_run_stranded_file_recovery(tmp_path, monkeypatch):
    """`--list` is the look-before-you-leap command. It used to share main()'s prologue,
    so listing a tool "recovered" it: a backup that differed from the target was written
    OVER the target and deleted. Under a live run that is the run's mutant being replaced
    behind its back, and its only on-disk original being thrown away."""
    tool = _tiny_repo(tmp_path)
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    bak = mc.backup_path(tool)
    bak.parent.mkdir(parents=True)
    bak.write_text("x = 'what a live run is holding as the original'\n", encoding="utf-8")
    before = tool.read_bytes()
    r = _run([str(tool), "--list"], cwd=tmp_path)
    assert json.loads(r.stdout)["mutants"] > 0
    assert tool.read_bytes() == before, "--list rewrote the target"
    assert bak.read_text(encoding="utf-8") == "x = 'what a live run is holding as the original'\n"


def test_list_still_waits_its_turn_behind_a_run_that_owns_the_tree(tmp_path, monkeypatch):
    """Reading is not exempt from the lock: the target is unstable while a run rewrites
    it, and a catalogue of a transient mutant is a wrong catalogue."""
    tool = _tiny_repo(tmp_path)
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    monkeypatch.delenv("MUTATION_SWEEP_ACTIVE", raising=False)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time; sys.path.insert(0, %r); import mutation_check as m; "
         "print(m.acquire_run_lock()[0], flush=True); time.sleep(30)" % str(REPO_ROOT / "tools")],
        stdout=subprocess.PIPE, text=True,
        env={**{k: v for k, v in os.environ.items() if k != "MUTATION_SWEEP_ACTIVE"},
             "MUTATION_REPO_ROOT": str(tmp_path)})
    try:
        assert holder.stdout.readline().strip() == "True"
        r = _run([str(tool), "--list", "--wait", "0"], cwd=tmp_path)
        out = json.loads(r.stdout)
        assert out.get("code") == "run_in_flight"
        # The refusal is where a session decides how to wait. A process-name poll matches
        # the poller's own shell whenever its loop body names the tool, and never exits
        # (memory feedback_a_poller_must_not_match_itself, 2 fires). Point at the lock wait.
        assert not re.search(r"ps aux \| grep|pgrep", out["message"])
        assert "--wait" in out["message"]
    finally:
        holder.kill()
        holder.wait()


def test_a_test_file_that_hangs_when_run_alone_is_bounded_and_named(tmp_path):
    """The isolation pass ran each file with no timeout at all, so one file that hangs
    alone ate the rest of the tool's 5-hour budget. It is also not a FAILURE: nothing was
    learned about the file, so it must be reported as unmeasured and named."""
    tool = _tiny_repo(tmp_path)
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import os, time\nimport sample_tool\n\n\ndef test_f():\n"
        "    if not os.environ.get('MUTATION_CHECK_ACTIVE'):\n"
        f"        time.sleep({ISOLATION_LIMITS['timed_out'][1]})\n"
        "    assert sample_tool.f(2) is True\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    started = time.time()
    r = _run([str(tool), "--isolation", "--json", *_isolation_timeout("timed_out")], cwd=tmp_path)
    took = time.time() - started
    result = json.loads(r.stdout)
    assert took < 300, f"the isolation pass was not bounded ({took:.0f}s)"
    assert [Path(p).name for p in result.get("isolation_timed_out", [])] == ["test_sample_tool.py"]
    assert result["isolation_failures"] == [], "a timeout is not evidence the file fails alone"
    assert result["status"] == "isolation_unmeasured"
    # C3 (ready-by-morning design R2): unmeasured is not failed, but it is not a pass.
    assert r.returncode == 2, "a timed-out isolation pass must not exit 0"



# --- 2026-10-06: a mutant that times out is unmeasured, not killed -------------

def _runnable_tiny_repo(tmp_path):
    """_tiny_repo plus the real conftest, so its test file can import the tool and a
    full (non --list) run gets past the baseline."""
    tool = _tiny_repo(tmp_path)
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    return tool


def _run_in_process_where_mutants_stall(tool, tmp_path, monkeypatch, capsys, timeout=3):
    """main() in this process with the pytest runner replaced: the real source passes at
    once and ANY mutant times out. No wall clock is involved, so machine load cannot turn
    the baseline into a timeout (11-25 18:38: four concurrent mutation runs pushed the
    baseline past a real 3 s limit and the test read an error result; 11-26 S4)."""
    original = tool.read_text(encoding="utf-8")

    class _Passed:
        returncode, stdout, stderr = 0, "", ""

    def fake_run(cmd, env=None, timeout=None, cwd=None, **_):
        if tool.read_text(encoding="utf-8") == original:
            return _Passed()
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    monkeypatch.setattr(mc, "_run_reaping_descendants", fake_run)
    monkeypatch.setattr(mc, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    test_file = tmp_path / "tests" / "scripts" / "test_sample_tool.py"

    # The runner above is fake, so the positive-control probe cannot see any file run the
    # target. Stub the probe to say the file ran and its control killed once. Passing
    # --allow-source-only here would record a false claim: this file is not a source reader
    # (org 2f, 2026-11-27, S1 --allow-source-only plan).
    def fake_files_that_run(_target, _original, files, _timeout, kills=None):
        if kills is not None:
            kills.update({str(f): 1 for f in files})
        return list(files)

    monkeypatch.setattr(mc, "files_that_run", fake_files_that_run)
    monkeypatch.setattr(mc.sys, "argv", ["mutation_check.py", str(tool), "--tests",
                                         str(test_file), "--json", "--timeout", str(timeout)])
    capsys.readouterr()
    try:
        mc.main()
    except SystemExit:
        pass
    finally:
        mc.release_run_lock()     # in-process: main() keeps the tree lock until exit
    assert tool.read_text(encoding="utf-8") == original, "the source was not restored"
    return json.loads(capsys.readouterr().out)


def test_a_mutant_whose_tests_time_out_is_not_scored_as_killed(tmp_path, monkeypatch, capsys):
    """The limit is shared by the baseline and every mutant, and a night run measures
    about twice as slow as a day run. Scoring a timeout as a kill certified that a suite
    protects behaviour it never checked, on the nights the machine was merely slow."""
    tool = _tiny_repo(tmp_path)
    catalog = {m["op"] for m in json.loads(_run([str(tool), "--list"], cwd=tmp_path).stdout)["catalog"]}
    d = _run_in_process_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["timed_out"] >= 1, "no mutant stalled; the fixture proves nothing"
    assert d["killed"] == 0, "a stalled run was counted as a kill"
    assert d["weak_kill_count"] == 0, "a stalled run was counted as a crash-only kill"
    assert len(d["timed_out_mutants"]) == d["timed_out"]
    assert {m["op"] for m in d["timed_out_mutants"]} <= catalog
    assert {m["ended_by"] for m in d["timed_out_mutants"]} == {"time"}
    assert d["timeout"] == 3, "the limit that was hit is not on the record"


def test_a_run_leaves_the_process_signal_handlers_as_it_found_them(tmp_path, monkeypatch,
                                                                    capsys):
    """S5, 11-26: after an in-process run, _on_signal stayed the SIGINT handler, so a later
    test's KeyboardInterrupt became SystemExit(130). The run restores what it replaced."""
    import signal
    held = [s for s in mc._HELD_SIGNALS]
    before = {s: signal.getsignal(s) for s in held}
    tool = _tiny_repo(tmp_path)
    _run_in_process_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert {s: signal.getsignal(s) for s in held} == before


def test_a_second_run_puts_back_the_handlers_in_place_before_it_not_before_the_first(
        tmp_path, monkeypatch, capsys):
    """Hand mutation of 7ee9418f (S4, 11-26): with _PREV_HANDLERS never cleared, a second
    run kept the first run's entries and put back the handler from before run 1, not the
    one a caller installed between the runs."""
    import signal
    held = [s for s in mc._HELD_SIGNALS]
    before = {s: signal.getsignal(s) for s in held}

    def mine(_signum, _frame):
        pass

    try:
        (tmp_path / "a").mkdir()
        tool = _tiny_repo(tmp_path / "a")
        _run_in_process_where_mutants_stall(tool, tmp_path / "a", monkeypatch, capsys)
        for s in held:
            signal.signal(s, mine)
        (tmp_path / "b").mkdir()
        tool = _tiny_repo(tmp_path / "b")
        _run_in_process_where_mutants_stall(tool, tmp_path / "b", monkeypatch, capsys)
        assert {s: signal.getsignal(s) for s in held} == {s: mine for s in held}
    finally:
        for s, h in before.items():
            signal.signal(s, signal.SIG_DFL if h is None else h)


def test_timeouts_without_survivors_are_not_a_clean_status(tmp_path, monkeypatch, capsys):
    """`ok` says every mutant got a verdict."""
    tool = _tiny_repo(tmp_path)
    tool.write_text("def f(x):\n    return not x\n", encoding="utf-8")
    d = _run_in_process_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["survived"] == 0 and d["timed_out"] >= 1, d
    assert d["status"] == "mutants_timed_out"


def test_a_real_kill_is_still_a_kill(tmp_path):
    """The other direction: the timeout branch must not swallow ordinary failures."""
    tool = _runnable_tiny_repo(tmp_path)
    r = _run([str(tool), "--json", "--timeout", "30"], cwd=tmp_path)
    d = json.loads(r.stdout)
    assert d["killed"] >= 1 and d["timed_out"] == 0 and d["timed_out_mutants"] == []
    assert d["status"] in ("ok", "survivors")
    assert 0 < d["baseline_seconds"] < 30, "the unmutated suite's duration is not recorded"


# --- 2026-10-06: lock files for trees that are gone are removed ----------------

def _lock_file_for(store, root):
    enc = str(root).replace("%", "%25").replace("/", "%2F")
    f = store / (enc + mc.LOCK_SUFFIX)
    f.write_text("pid=1 since=2026-01-01T00:00:00", encoding="utf-8")
    return f


def test_lock_files_for_vanished_trees_are_removed_and_live_ones_kept(tmp_path, monkeypatch):
    """Releasing an flock leaves the file. 1,083 had piled up in the shared store, one per
    throwaway test repo, with nothing to remove them."""
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    live_tree = tmp_path / "still here"
    live_tree.mkdir()
    gone = _lock_file_for(store, tmp_path / "deleted" / "repo")
    kept = _lock_file_for(store, live_tree)
    bystander = store / "something.else"
    bystander.write_text("x", encoding="utf-8")
    assert mc.prune_stale_locks() == [gone]
    assert not gone.exists()
    assert kept.exists(), "a lock whose tree exists may be the one a run is about to take"
    assert bystander.exists(), "only lock files are this function's to remove"


def test_a_stale_looking_lock_that_a_process_holds_is_left_alone(tmp_path, monkeypatch):
    import fcntl
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    held = _lock_file_for(store, tmp_path / "deleted" / "repo")
    fd = os.open(held, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert mc.prune_stale_locks() == []
        assert held.exists()
    finally:
        os.close(fd)


def test_pruning_locks_with_no_store_is_a_no_op(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "never made"))
    assert mc.prune_stale_locks() == []


def test_a_full_run_prunes_stale_locks_and_list_does_not(tmp_path, monkeypatch):
    """Wired, not merely defined; and --list stays read-only."""
    tool = _runnable_tiny_repo(tmp_path)
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    stale = _lock_file_for(store, tmp_path / "deleted" / "repo")
    _run([str(tool), "--list"], cwd=tmp_path)
    assert stale.exists(), "--list removed a file from the shared store"
    r = _run([str(tool), "--json", "--timeout", "30"], cwd=tmp_path)
    assert json.loads(r.stdout)["killed"] >= 1
    assert not stale.exists()


# --- 2026-10-06: a word in a string is not a reference to a tool ---------------

class TestAWordInAStringLiteralIsNotAReference:
    """tools/sweep.py was mapped to 14 test files, 10 of them through the English word
    "sweep" in an assertion message or in the job name "mutation-sweep". One was
    test_mutation_sweep.py, slow enough that sweep.py could never be measured inside the
    time limit. A string literal has to LOOK like a reference to count.

    The fixtures use a made-up tool, `plover`. Written with the real name, this file's own
    literals mapped it to that tool, which is the defect being tested."""

    def _mapped(self, tmp_path, body, stem="plover"):
        tests = tmp_path / "tests" / "scripts"
        tests.mkdir(parents=True, exist_ok=True)
        (tests / "test_x.py").write_text(body, encoding="utf-8")
        tools = tmp_path / "tools"
        tools.mkdir(exist_ok=True)
        (tools / f"{stem}.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        return {p.name for p in mc.map_tests(tools / f"{stem}.py", repo_root=tmp_path)}

    @pytest.mark.parametrize("body", [
        "def test_a():\n    assert 1 == 1, 'hardening the plover would make every tool an error'\n",
        "JOB = 'com.example.mutation-plover'\n\n\ndef test_a():\n    assert JOB\n",
        "PLIST = 'mutation-plover.plist'\n\n\ndef test_a():\n    assert PLIST\n",
        "def test_a(monkeypatch):\n    monkeypatch.setattr('other.plover.f', lambda: 2)\n",
        "def test_a():\n    assert 'mytools.plover'\n",
        "def test_a():\n    assert 'post plover suite'\n",
        "STAMP = '<!-- plover: recipient=jane doe -->'\n\n\ndef test_a():\n    assert STAMP\n",
    ])
    def test_the_name_as_one_word_among_others_does_not_select(self, tmp_path, body):
        assert self._mapped(tmp_path, body) == set()

    @pytest.mark.parametrize("body", [
        "import subprocess\n\n\ndef test_a():\n    subprocess.run(['python3', 'tools/plover.py'])\n",
        "from pathlib import Path\nTOOL = Path('tools') / 'plover.py'\n\n\ndef test_a():\n    assert TOOL\n",
        "import importlib\n\n\ndef test_a():\n    assert importlib.import_module('plover')\n",
        "def test_a(monkeypatch):\n    monkeypatch.setattr('plover.f', lambda: 2)\n",
        "import plover\n\n\ndef test_a():\n    assert plover.f() == 1\n",
        "from plover import f\n\n\ndef test_a():\n    assert f() == 1\n",
        "import importlib\n\n\ndef test_a():\n    assert importlib.import_module('tools.plover')\n",
        "def test_a(monkeypatch):\n    monkeypatch.setattr('tools.plover.f', lambda: 2)\n",
    ])
    def test_every_way_a_test_really_reaches_a_tool_still_selects(self, tmp_path, body):
        assert self._mapped(tmp_path, body) == {"test_x.py"}

    def test_a_longer_name_that_ends_with_this_one_is_a_different_tool(self, tmp_path):
        body = ("import subprocess\n\n\ndef test_a():\n"
                "    subprocess.run(['python3', 'tools/mutation_plover.py'])\n")
        assert self._mapped(tmp_path, body) == set()

    def test_a_file_that_will_not_parse_stays_selected(self, tmp_path):
        assert self._mapped(tmp_path, "def test_a(:\n    'plover'\n") == {"test_x.py"}


def test_the_real_sweep_helper_is_no_longer_graded_by_the_mutation_sweep_suite():
    """Real data, not a fixture: the pairing this change exists to remove."""
    # The name is assembled so that this file does not itself contain a reference to it.
    helper = REPO_ROOT / "tools" / ("swee" + "p.py")
    mapped = {p.name for p in mc.map_tests(helper, repo_root=REPO_ROOT)}
    assert "test_mutation_sweep.py" not in mapped
    assert "test_mutation_check.py" not in mapped, "this file now names the helper itself"
    assert "test_launchd_install.py" not in mapped, "'mutation-sweep.plist' is a job name"
    assert {"test_sweep_helper.py", "test_sweep_signature_guard.py"} <= mapped


def test_pruning_never_opens_the_lock_of_a_tree_that_exists(tmp_path, monkeypatch):
    """Taking a live tree's lock, even for an instant, can refuse the run that wants it."""
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    live_tree = tmp_path / "still here"
    live_tree.mkdir()
    kept = _lock_file_for(store, live_tree)
    opened = []
    real_open = os.open
    monkeypatch.setattr(mc.os, "open", lambda p, *a, **k: opened.append(str(p)) or real_open(p, *a, **k))
    assert mc.prune_stale_locks() == []
    assert str(kept) not in opened


def test_a_tree_created_while_its_stale_lock_is_being_checked_keeps_the_lock(tmp_path, monkeypatch):
    """pytest reuses its temp directory names, so "gone" can stop being true mid-check."""
    import fcntl
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    tree = tmp_path / "comes back"
    lock = _lock_file_for(store, tree)
    real_flock = fcntl.flock

    def flock_then_the_tree_appears(fd, op):
        real_flock(fd, op)
        tree.mkdir()

    monkeypatch.setattr(mc.fcntl, "flock", flock_then_the_tree_appears)
    assert mc.prune_stale_locks() == []
    assert lock.exists()


# --- the run says what state it left the target in, and never destroys an edit ---------
#
# Two rules, both overdue. (1) The tool restored its target without checking that the
# restore took and without saying anything, so a run that was killed gave no line to read
# afterwards. (2) Every write to the target, the next mutant and the final restore alike,
# replaced whatever was on disk. An edit another session made during the run was
# overwritten and nothing recorded it. The tool now replaces only content it wrote itself
# (the pre-run content or its last mutant) and reports anything else instead of touching it.

MARK = "# line added by another session\n"


def _fixture_whose_test_edits_the_target(tmp_path, condition):
    """A subject, plus a test file in which one test plays the other session.

    `condition` is a Python expression over `active` (set in every test process the tool
    starts for the baseline and for mutants) and `mutant_on_disk` (set only for mutants).
    The editing test is named to run first, so `pytest -x` cannot stop before it.
    """
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text("def classify(n):\n    if n > 0:\n        return 'pos'\n    return 'neg'\n",
                   encoding="utf-8")
    t = tmp_path / "test_subject.py"
    t.write_text(textwrap.dedent("""
        import os, pathlib, sys; sys.path.insert(0, r'%(tools)s')
        from subject import classify
        TARGET = pathlib.Path(r'%(src)s')
        MARK = %(mark)r
        def test_aa_another_session_edits_the_file():
            active = os.environ.get("MUTATION_CHECK_ACTIVE")
            mutant_on_disk = os.environ.get("MUTATION_CHECK_TARGET")
            text = TARGET.read_text(encoding="utf-8")
            if (%(condition)s) and MARK not in text:
                TARGET.write_text(text + MARK, encoding="utf-8")
        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
    """ % {"tools": tmp_path / "tools", "src": src, "mark": MARK, "condition": condition}),
        encoding="utf-8")
    return src, t


def _asides(store, suffix):
    return sorted(Path(store).glob("*" + suffix))


def test_an_edit_made_during_the_baseline_is_not_overwritten_by_the_first_mutant(
        tmp_path, monkeypatch):
    store = tmp_path / "store"
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    src, t = _fixture_whose_test_edits_the_target(tmp_path, "active and not mutant_on_disk")
    original = src.read_text(encoding="utf-8")

    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)

    assert src.read_text(encoding="utf-8") == original + MARK, \
        "the other session's edit was overwritten or reverted"
    d = json.loads(r.stdout)
    assert (r.returncode, d["status"], d["code"]) == (1, "error", "target_diverged")
    assert "TARGET NOT RESTORED" in r.stderr and str(src) in r.stderr
    saved = _asides(store, mc.ASIDE_ORIGINAL)
    assert len(saved) == 1 and saved[0].read_text(encoding="utf-8") == original, \
        "the pre-run content must be kept somewhere, it may not be in git"
    assert d["original_saved_at"] == str(saved[0])
    assert not mc.backup_path(src).exists(), \
        "a backup left here is written over the edit by the next run's stranded-file recovery"


def test_an_edit_made_on_top_of_a_mutant_is_not_overwritten_by_the_next_mutant(
        tmp_path, monkeypatch):
    store = tmp_path / "store"
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    src, t = _fixture_whose_test_edits_the_target(tmp_path, "mutant_on_disk")
    original = src.read_text(encoding="utf-8")

    # --no-line-map (2026-11-04): the "other session" here is a test that never executes
    # the target, so per-line selection would never run it against a mutant and the edit
    # this test needs would never happen. The file-tier path is the one this test was
    # written for; the subset path has its own test in test_mutation_check_speed.py.
    r = _run([str(src), "--tests", str(t), "--no-line-map"], cwd=tmp_path)

    left = src.read_text(encoding="utf-8")
    assert left.endswith(MARK) and left != original + MARK, \
        "expected the first mutant plus the other session's line, left as found"
    assert json.loads(r.stdout)["code"] == "target_diverged" and r.returncode == 1
    mutant = _asides(store, mc.ASIDE_MUTANT)
    assert len(mutant) == 1 and mutant[0].read_text(encoding="utf-8") + MARK == left, \
        "the last mutant is kept so a diff against the target shows exactly the foreign edit"
    assert _asides(store, mc.ASIDE_ORIGINAL)[0].read_text(encoding="utf-8") == original


def test_an_edit_made_after_the_restore_is_not_reverted_when_the_process_exits(tmp_path):
    """The isolation pass runs after the target is restored, and can take minutes. The
    exit-time restore used to compare the file with the pre-run content again and write
    the pre-run content back, reverting anything edited in that window."""
    src, t = _fixture_whose_test_edits_the_target(tmp_path, "not active")
    original = src.read_text(encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--isolation"], cwd=tmp_path)
    assert "isolation_failures" in json.loads(r.stdout), "the isolation pass did not run"
    assert src.read_text(encoding="utf-8") == original + MARK


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signalled_run_says_that_the_target_was_restored(tmp_path, sig):
    """After killing a run the question is always "what is on disk now". The run answers
    it on the way out, on stderr, naming the file."""
    src, t = _slow_fixture(tmp_path)
    original = src.read_text(encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(TOOL), str(src), "--tests", str(t)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(tmp_path),
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "MUTATION_REPO_ROOT": str(tmp_path),
             "MUTATION_BACKUP_DIR": str(tmp_path / "store")})
    deadline = time.time() + 60
    while src.read_text(encoding="utf-8") == original:
        if proc.poll() is not None or time.time() > deadline:
            proc.kill()
            pytest.fail("the run never wrote a mutant to disk")
        time.sleep(0.02)
    proc.send_signal(sig)
    try:
        _, err = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        pytest.fail("the tool did not exit after being signalled")
    assert src.read_text(encoding="utf-8") == original
    assert proc.returncode == 128 + int(sig)
    assert f"stopped by {sig.name}" in err and str(src) in err
    assert "restored to its pre-run content" in err
    assert "NOT RESTORED" not in err


def test_a_signalled_run_does_not_overwrite_an_edit_and_says_so(tmp_path):
    src, t = _slow_fixture(tmp_path)
    original = src.read_text(encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(TOOL), str(src), "--tests", str(t)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(tmp_path),
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "MUTATION_REPO_ROOT": str(tmp_path),
             "MUTATION_BACKUP_DIR": str(tmp_path / "store")})
    deadline = time.time() + 60
    while src.read_text(encoding="utf-8") == original:
        if proc.poll() is not None or time.time() > deadline:
            proc.kill()
            pytest.fail("the run never wrote a mutant to disk")
        time.sleep(0.02)
    # The mutant's tests take at least 1.5s, so this lands well inside one mutant.
    edited = src.read_text(encoding="utf-8") + MARK
    src.write_text(edited, encoding="utf-8")
    proc.send_signal(signal.SIGTERM)
    try:
        _, err = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        pytest.fail("the tool did not exit after being signalled")
    assert src.read_text(encoding="utf-8") == edited, "the edit was overwritten on the way out"
    assert "TARGET NOT RESTORED" in err and str(src) in err
    assert "restored to its pre-run content" not in err
    assert _asides(tmp_path / "store", mc.ASIDE_ORIGINAL)[0].read_text(encoding="utf-8") == original


@pytest.fixture
def armed(tmp_path, monkeypatch):
    """A target armed the way main() arms it, with its own backup store."""
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    (tmp_path / "store").mkdir()
    src = tmp_path / "s.py"
    original = "x = 1\n"
    src.write_text(original, encoding="utf-8")
    mc.backup_path(src).write_text(original, encoding="utf-8")
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    mc.arm_restore(src, original)
    yield src, original
    for s, handler in before.items():
        signal.signal(s, handler)
    mc._IN_FLIGHT = None


def test_restore_reports_restored_only_after_reading_the_file_back(armed, capfd):
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    outcome = mc._restore_in_flight()
    assert outcome["state"] == mc.RESTORED and src.read_text(encoding="utf-8") == original
    assert capfd.readouterr().err == "", "a clean restore on a normal exit prints nothing"


def test_restore_leaves_foreign_content_alone_and_reports_it(armed, capfd):
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    src.write_text("x = 999\ny = 2\n", encoding="utf-8")       # another session's edit
    outcome = mc._restore_in_flight()
    assert outcome["state"] == mc.DIVERGED
    assert src.read_text(encoding="utf-8") == "x = 999\ny = 2\n"
    assert Path(outcome["original_saved_at"]).read_text(encoding="utf-8") == original
    assert Path(outcome["mutant_saved_at"]).read_text(encoding="utf-8") == "x = 999\n"
    assert not mc.backup_path(src).exists()
    err = capfd.readouterr().err
    assert "TARGET NOT RESTORED" in err and outcome["original_saved_at"] in err


def test_a_second_restore_call_repeats_the_outcome_and_touches_nothing(armed):
    """atexit calls it again after main already has. By then the tool no longer owns the
    file, so whatever is there stays."""
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    first = mc._restore_in_flight()
    src.write_text("x = 5\n", encoding="utf-8")                # edited after the restore
    assert mc._restore_in_flight() == first
    assert src.read_text(encoding="utf-8") == "x = 5\n"


def test_write_mutant_refuses_when_the_file_is_not_what_this_run_left_there(armed):
    src, original = armed
    src.write_text("x = 1\n# edited during the baseline\n", encoding="utf-8")
    with pytest.raises(mc.TargetDiverged):
        mc.write_mutant(src, original, "x = 999\n")
    assert src.read_text(encoding="utf-8") == "x = 1\n# edited during the baseline\n"


def test_write_mutant_accepts_the_pre_run_content_and_its_own_last_mutant(armed):
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")                # over the pre-run content
    mc.write_mutant(src, original, "x = 998\n")                # over its own last mutant
    src.write_text(original, encoding="utf-8")                 # someone put the original back
    mc.write_mutant(src, original, "x = 997\n")
    assert src.read_text(encoding="utf-8") == "x = 997\n"


def test_a_restore_that_cannot_write_is_reported_and_keeps_the_backup(armed, capfd, monkeypatch):
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    real = Path.write_text

    def refuse(self, *a, **k):
        if self == src:
            raise PermissionError("read-only for this test")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", refuse)
    outcome = mc._restore_in_flight()
    assert outcome["state"] == mc.FAILED and "PermissionError" in outcome["error"]
    assert mc.backup_path(src).read_text(encoding="utf-8") == original, \
        "the backup is the only copy of the pre-run content now; it must survive"
    err = capfd.readouterr().err
    assert "TARGET NOT RESTORED" in err and str(mc.backup_path(src)) in err


def test_a_restore_that_does_not_take_is_reported_not_assumed(armed, capfd, monkeypatch):
    """Replaces the old assert_intact test. A write that returns without changing the file
    must be caught by reading the file back, not trusted."""
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    real = Path.write_text
    monkeypatch.setattr(Path, "write_text",
                        lambda self, *a, **k: None if self == src else real(self, *a, **k))
    outcome = mc._restore_in_flight()
    assert outcome["state"] == mc.FAILED
    assert "TARGET NOT RESTORED" in capfd.readouterr().err


def test_a_deleted_target_is_put_back(armed):
    """Nothing is on disk to destroy, and the old code dropped the backup here too."""
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    src.unlink()
    assert mc._restore_in_flight()["state"] == mc.RESTORED
    assert src.read_text(encoding="utf-8") == original


def test_termination_signals_are_held_while_the_target_is_being_written(armed, monkeypatch):
    """A handler that ran between the truncate and the write would find an empty file,
    take it for someone else's content, and leave it empty."""
    src, original = armed
    seen = []
    real = Path.write_text

    def spy(self, *a, **k):
        seen.append(signal.pthread_sigmask(signal.SIG_BLOCK, []))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", spy)
    mc.write_mutant(src, original, "x = 999\n")
    assert seen and {signal.SIGTERM, signal.SIGINT} <= seen[0]
    assert signal.SIGTERM not in signal.pthread_sigmask(signal.SIG_BLOCK, []), \
        "the signals must be released again after the write"


def test_the_signal_handler_reports_on_stderr_and_exits_with_the_signal_code(armed, capfd):
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    with pytest.raises(SystemExit) as exc:
        mc._on_signal(signal.SIGTERM, None)
    assert exc.value.code == 128 + int(signal.SIGTERM)
    err = capfd.readouterr().err
    assert "stopped by SIGTERM" in err and "restored to its pre-run content" in err


# --- HEAD is reported, the pre-run content is what gets restored -------------------------

def _git(cwd, *args):
    """git in a throwaway repo, with every GIT_* variable of the caller removed so a test
    started from a hook can never reach the real index."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-c", "user.name=placeholder", "-c",
                    "user.email=placeholder@example.invalid", "-c", "commit.gpgsign=false",
                    "-c", "core.hooksPath=/dev/null", *args],
                   cwd=str(cwd), env=env, check=True, capture_output=True)


def _committed_fixture(tmp_path):
    src, t = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
    """ % (tmp_path / "tools"))
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "tools/subject.py")
    _git(tmp_path, "commit", "-q", "-m", "placeholder")
    return src, t


def test_matches_head_is_true_false_or_unknown(tmp_path):
    src, _ = _committed_fixture(tmp_path / "repo")
    root = tmp_path / "repo"
    committed = src.read_text(encoding="utf-8")
    assert mc.matches_head(src, committed, root) is True
    assert mc.matches_head(src, committed + "# uncommitted\n", root) is False
    outside = tmp_path / "elsewhere" / "x.py"
    outside.parent.mkdir()
    outside.write_text("x = 1\n", encoding="utf-8")
    assert mc.matches_head(outside, "x = 1\n", outside.parent) is None, \
        "not a git checkout: unknown, never a guess"


def test_a_file_with_uncommitted_edits_is_restored_to_those_edits_not_to_head(tmp_path):
    """Restoring to HEAD would delete the uncommitted work the run started from."""
    src, t = _committed_fixture(tmp_path)
    uncommitted = src.read_text(encoding="utf-8") + "# work in progress, not committed\n"
    src.write_text(uncommitted, encoding="utf-8")
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    d = json.loads(r.stdout)
    assert src.read_text(encoding="utf-8") == uncommitted
    assert d["target_matched_head_at_start"] is False and d["target_restored"] is True
    assert "differs from git HEAD" in r.stderr


def test_a_committed_file_is_reported_as_matching_head_and_no_note_is_printed(tmp_path):
    src, t = _committed_fixture(tmp_path)
    r = _run([str(src), "--tests", str(t)], cwd=tmp_path)
    assert json.loads(r.stdout)["target_matched_head_at_start"] is True
    assert "differs from git HEAD" not in r.stderr


def test_the_failure_report_says_whether_git_can_recover_the_pre_run_content(armed, capfd):
    src, original = armed
    mc._HEAD_MATCHED = False
    mc.write_mutant(src, original, "x = 999\n")
    src.write_text("x = 3\n", encoding="utf-8")
    mc._restore_in_flight()
    assert "NOT in git" in capfd.readouterr().err


def test_arming_forgets_what_an_earlier_run_in_the_same_process_wrote(armed, tmp_path):
    """Otherwise a second target that happens to hold the text the first run wrote last
    (its restore) would be taken for this run's own content and written over."""
    src, original = armed
    mc.write_mutant(src, original, "x = 999\n")
    mc._restore_in_flight()                                    # last write: "x = 1\n"
    other = tmp_path / "other.py"
    other.write_text("y = 1\n", encoding="utf-8")
    mc.arm_restore(other, "y = 1\n")
    other.write_text(original, encoding="utf-8")               # someone else's content
    with pytest.raises(mc.TargetDiverged):
        mc.write_mutant(other, "y = 1\n", "y = 2\n")
    assert other.read_text(encoding="utf-8") == original


# --- live wired targets (feedback_never_mutation_sweep_wired_hooks_in_a_live_session) ---
# mutation_check rewrites its target in place. When the target is a WIRED hook, or a
# module every wired hook imports, the session's own Bash/Write/Edit calls are judged by
# whatever mutant is on disk. Fired 3x through this tool directly (2026-09-07, 10-01,
# 10-22); mutation_sweep's CLAUDECODE skip never saw those runs. The refusal lives in the
# tool so it holds for every caller.

_HOOK_SRC = "def f(x):\n    if x > 1:\n        return True\n    return False\n"
LIVE = {"CLAUDECODE": "1"}


def _hook_repo(root, name="check_x.py", wire=True):
    """A committed throwaway repo; with `wire`, its settings wire tools/<name> as a hook."""
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "scripts").mkdir(parents=True)
    tool = root / "tools" / name
    tool.write_text(_HOOK_SRC, encoding="utf-8")
    stem = Path(name).stem
    test = root / "tests" / "scripts" / f"test_{stem}.py"
    test.write_text("import sys\nfrom pathlib import Path\n"
                    "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))\n"
                    f"import {stem}\n\n\ndef test_f():\n    assert {stem}.f(2) is True\n"
                    f"    assert {stem}.f(0) is False\n", encoding="utf-8")
    if wire:
        (root / ".claude").mkdir()
        (root / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command",
                                           "command": f"python3 tools/{name}"}]}]}}),
            encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "placeholder")
    return tool, test


def _code(r):
    try:
        return json.loads(r.stdout).get("code")
    except json.JSONDecodeError:
        return None


def test_a_wired_hook_is_refused_in_a_live_session_and_left_untouched(tmp_path):
    tool, test = _hook_repo(tmp_path)
    before = tool.read_bytes()
    r = _run([str(tool), "--tests", str(test)], cwd=tmp_path, env_extra=LIVE)
    assert r.returncode == 1
    assert _code(r) == "live_wired_target_refused"
    assert "git worktree add" in json.loads(r.stdout)["message"]
    assert tool.read_bytes() == before
    assert not mc.backup_path(tool).exists()


def test_a_module_every_hook_imports_is_refused_in_a_live_session(tmp_path):
    tool, test = _hook_repo(tmp_path, name="hook_runtime.py", wire=False)
    before = tool.read_bytes()
    r = _run([str(tool), "--tests", str(test)], cwd=tmp_path, env_extra=LIVE)
    assert r.returncode == 1
    assert _code(r) == "live_wired_target_refused"
    assert tool.read_bytes() == before


def test_a_wired_hook_is_measured_when_no_session_is_live(tmp_path):
    """Unattended runs (launchd) have no exposure; refusing them would hole the baseline."""
    tool, test = _hook_repo(tmp_path)
    r = _run([str(tool), "--tests", str(test)], cwd=tmp_path)
    assert _code(r) != "live_wired_target_refused"
    assert r.returncode == 0, r.stdout + r.stderr


def test_allow_live_wired_overrides_the_refusal(tmp_path):
    tool, test = _hook_repo(tmp_path)
    r = _run([str(tool), "--tests", str(test), "--allow-live-wired"], cwd=tmp_path,
             env_extra=LIVE)
    assert _code(r) != "live_wired_target_refused"
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_wired_hook_is_measured_inside_a_linked_worktree(tmp_path):
    """The documented recipe: the hook file the session runs is never the one rewritten."""
    _hook_repo(tmp_path / "repo")
    wt = tmp_path / "wt"
    _git(tmp_path / "repo", "worktree", "add", "-q", "--detach", str(wt))
    tool = wt / "tools" / "check_x.py"
    r = _run([str(tool), "--tests", str(wt / "tests" / "scripts" / "test_check_x.py")],
             cwd=wt, env_extra=LIVE)
    assert _code(r) != "live_wired_target_refused"
    assert r.returncode == 0, r.stdout + r.stderr


def test_an_unwired_target_is_measured_in_a_live_session(tmp_path):
    tool, test = _hook_repo(tmp_path, name="sample_tool.py")
    other, other_test = tool.with_name("plain_tool.py"), test.with_name("test_plain_tool.py")
    other.write_text(_HOOK_SRC, encoding="utf-8")
    other_test.write_text(test.read_text(encoding="utf-8").replace("sample_tool", "plain_tool"),
                          encoding="utf-8")
    r = _run([str(other), "--tests", str(other_test)], cwd=tmp_path, env_extra=LIVE)
    assert _code(r) != "live_wired_target_refused"
    assert r.returncode == 0, r.stdout + r.stderr


def test_hook_runtime_needs_scoped_tests_in_a_live_session(tmp_path):
    """Unscoped, every hook_runtime mutant ran the full suite: 16 min each (2026-10-22)."""
    tool, _ = _hook_repo(tmp_path, name="hook_runtime.py", wire=False)
    before = tool.read_bytes()
    r = _run([str(tool), "--allow-live-wired"], cwd=tmp_path, env_extra=LIVE)
    assert r.returncode == 1
    assert _code(r) == "tests_required"
    assert tool.read_bytes() == before


def test_an_unreadable_hook_registry_refuses_rather_than_reading_as_empty(tmp_path):
    tool, test = _hook_repo(tmp_path)
    (tmp_path / ".claude" / "settings.json").write_text("{not json", encoding="utf-8")
    r = _run([str(tool), "--tests", str(test)], cwd=tmp_path, env_extra=LIVE)
    assert _code(r) == "live_wired_target_refused"


def test_listing_a_wired_hook_is_not_refused(tmp_path):
    """--list rewrites nothing, so it carries none of the hazard."""
    tool, _ = _hook_repo(tmp_path)
    r = _run([str(tool), "--list"], cwd=tmp_path, env_extra=LIVE)
    assert r.returncode == 0 and json.loads(r.stdout)["status"] == "ok"


# run_lock_held answers "is a run alive for this repo" from the flock itself, for callers
# that used to grep process names (codex_verify, 556.F3).
def test_run_lock_held_is_true_only_while_a_process_holds_the_lock(tmp_path, monkeypatch):
    import fcntl
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    assert mc.run_lock_held(repo) is False, "no lock file yet: no run has started"
    lock = _lock_file_for(store, repo)
    assert mc.run_lock_held(repo) is False, "a released lock file is not a live run"
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert mc.run_lock_held(repo) is True
    finally:
        os.close(fd)
    assert mc.run_lock_held(repo) is False, "the probe must not leave the lock taken"
    assert lock.exists(), "probing never deletes the lock file"


def test_run_lock_held_is_scoped_to_its_own_repo(tmp_path, monkeypatch):
    import fcntl
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    a, b = (tmp_path / "a").resolve(), (tmp_path / "b").resolve()
    a.mkdir(); b.mkdir()
    fd = os.open(_lock_file_for(store, a), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert mc.run_lock_held(a) is True
        assert mc.run_lock_held(b) is False
    finally:
        os.close(fd)


def test_run_lock_held_says_alive_when_the_lock_cannot_be_opened(tmp_path, monkeypatch):
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(store))
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    _lock_file_for(store, repo)

    def denied(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(mc.os, "open", denied)
    assert mc.run_lock_held(repo) is True


# --- the execution probe and the two-tier run (2026-10-25) ----------------------------

def test_instrumented_runs_the_marker_after_the_docstring_and_future_imports(tmp_path):
    marker = tmp_path / "ran"
    src = '"""Doc."""\nfrom __future__ import annotations\nimport os\nX = 1\n'
    text = mc.instrumented(src, marker)
    lines = text.splitlines()
    assert lines[:2] == ['"""Doc."""', "from __future__ import annotations"]
    assert "touch()" in lines[2] and lines[3] == "import os"
    exec(compile(text, "t", "exec"), {})
    assert marker.exists()


def test_instrumented_handles_a_decorated_first_statement_and_an_empty_module(tmp_path):
    marker = tmp_path / "ran"
    text = mc.instrumented("@staticmethod\ndef f():\n    pass\n", marker)
    assert text.splitlines()[0].endswith("touch()") and text.splitlines()[1] == "@staticmethod"
    assert "touch()" in mc.instrumented('"""only a docstring"""', marker)


def test_instrumented_refuses_a_statement_sharing_a_line_with_the_previous_one(tmp_path):
    assert mc.instrumented("from __future__ import annotations; import os\n", tmp_path / "m") is None


def test_a_file_that_never_runs_the_target_is_left_out_of_the_fast_tier(tmp_path):
    """And a mutant only it can see is still killed: survivors are rechecked in full."""
    src, runs = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_pos(): assert classify(1) == 'pos'
    """ % (tmp_path / "tools"))
    reads = tmp_path / "test_reads_source.py"
    reads.write_text(textwrap.dedent("""
        from pathlib import Path
        def test_neg_branch_is_written():
            assert "return 'neg'" in Path(r'%s').read_text()
    """ % src), encoding="utf-8")
    r = _run([str(src), "--tests", str(runs), str(reads), "--allow-source-only", str(reads)],
             cwd=tmp_path)
    d = json.loads(r.stdout)
    assert d["fast_tests"] == [str(runs)]
    assert d["full_reruns"] >= 1
    assert not [s for s in d["survivors"] if "'neg'" in s["source"]], d["survivors"]
    assert src.read_text().startswith("def classify")      # restored, marker gone


def test_with_no_file_left_out_there_is_one_tier(tmp_path):
    src, t = _fixture_pair(tmp_path, """
        import sys; sys.path.insert(0, r'%s')
        from subject import classify
        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
    """ % (tmp_path / "tools"))
    d = json.loads(_run([str(src), "--tests", str(t)], cwd=tmp_path).stdout)
    assert d["fast_tests"] == [str(t)] and d["full_reruns"] == 0


# --- --in-worktree (2026-10-27) -----------------------------------------------------------

def test_worktree_argv_drops_only_the_flag():
    assert mc.worktree_argv(["tools/x.py", "--in-worktree", "--isolation", "--timeout", "9"]) == \
        ["tools/x.py", "--isolation", "--timeout", "9"]


def _git_repo(tmp_path):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        subprocess.run(["git"] + list(a), cwd=str(tmp_path), env=env, capture_output=True)
    git("init", "-q")
    for d in ("tools", "tests", "docs"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "f.py").write_text("x = 1\n")
    git("add", "-A"); git("commit", "-qm", "base")
    return tmp_path


def test_a_clean_tree_has_no_uncommitted_inputs(tmp_path):
    assert mc.uncommitted_inputs(_git_repo(tmp_path)) == []


def test_an_edited_tool_or_test_is_an_uncommitted_input(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "tools" / "f.py").write_text("x = 2\n")
    (repo / "tests" / "new_test.py").write_text("y = 1\n")
    assert sorted(mc.uncommitted_inputs(repo)) == ["tests/new_test.py", "tools/f.py"]


def test_an_edit_outside_tools_and_tests_does_not_count(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "docs" / "f.py").write_text("x = 2\n")
    assert mc.uncommitted_inputs(repo) == []


def test_the_live_refusal_names_the_in_worktree_flag():
    msg = mc.LIVE_WIRED_MESSAGE.format(name="check_x.py")
    assert "--in-worktree" in msg and "commit" in msg.lower()


def test_only_the_runs_own_inputs_block_when_scoped(tmp_path):
    """Another session's uncommitted tool must not block a run on an unrelated target."""
    repo = _git_repo(tmp_path)
    (repo / "tools" / "f.py").write_text("x = 2\n")
    (repo / "tools" / "other.py").write_text("y = 1\n")
    assert mc.uncommitted_inputs(repo, only={"tools/f.py"}) == ["tools/f.py"]
    assert mc.uncommitted_inputs(repo, only={"tools/g.py"}) == []


# --- --in-worktree from inside a linked worktree (FT:26, 2026-11-16) -------------------
# The flag used to be skipped when the caller was already in a linked worktree, so the
# run mutated that worktree in place and froze it: 5+ fires, one worktree frozen ~8 h
# (output/overnight-merge-back/110726-swarm-failure-table.md row 7). The flag's help
# promises a throwaway worktree made from HEAD, so it is honored from anywhere.

_STUB = (
    "import json, os, sys\nfrom pathlib import Path\n"
    "Path(os.environ['STUB_RECORD']).write_text(json.dumps({\n"
    "    'cwd': os.getcwd(), 'argv': sys.argv[1:],\n"
    "    'repo_root': os.environ.get('MUTATION_REPO_ROOT'),\n"
    "    'marker': os.environ.get('MUTATION_IN_WORKTREE_CHILD'),\n"
    "    'target_text': Path('tools/plain.py').read_text()}))\n")


def _linked_wt_with_stub(tmp_path):
    """A repo whose committed tools/mutation_check.py is a stub that records where it ran,
    plus a linked worktree one commit ahead of the main checkout."""
    repo = tmp_path / "repo"
    tool, test = _hook_repo(repo, name="plain.py", wire=False)
    (repo / "tools" / "mutation_check.py").write_text(_STUB, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "stub")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    (wt / "tools" / "plain.py").write_text(_HOOK_SRC + "# side\n", encoding="utf-8")
    _git(wt, "commit", "-qam", "side")
    return wt


def test_in_worktree_from_a_linked_worktree_runs_in_a_fresh_one(tmp_path):
    wt = _linked_wt_with_stub(tmp_path)
    before = (wt / "tools" / "plain.py").read_bytes()
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in-worktree", "--isolation"], cwd=wt,
             env_extra={"STUB_RECORD": str(record)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert record.exists(), "the flag was ignored: the run happened in the caller's tree"
    got = json.loads(record.read_text())
    child = Path(got["cwd"]).resolve()
    assert child != wt.resolve() and child != (tmp_path / "repo").resolve()
    assert got["argv"] == ["tools/plain.py", "--isolation"]
    assert got["target_text"].endswith("# side\n")        # made from the CALLER'S HEAD
    assert Path(got["repo_root"]).resolve() == child       # never pointed back at wt
    assert (wt / "tools" / "plain.py").read_bytes() == before
    assert not child.exists()                              # and removed afterwards


def test_in_worktree_from_a_linked_worktree_refuses_uncommitted_inputs(tmp_path):
    """Honoring the flag includes its refusal: a dirty target is not mutated in place."""
    wt = _linked_wt_with_stub(tmp_path)
    (wt / "tools" / "plain.py").write_text(_HOOK_SRC + "# dirty\n", encoding="utf-8")
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in-worktree"], cwd=wt,
             env_extra={"STUB_RECORD": str(record)})
    assert r.returncode == 1
    assert _code(r) == "uncommitted_inputs"
    assert not record.exists()
    assert (wt / "tools" / "plain.py").read_text() == _HOOK_SRC + "# dirty\n"


@pytest.mark.parametrize("flag", ["--in", "--in-", "--in-w", "--in-worktre", "--in-worktree"])
def test_worktree_argv_drops_every_abbreviation_argparse_accepts(flag):
    """Grok 214344b883 F1: argparse takes a unique prefix, so `--in` reached the child.
    With the flag now honored inside a linked worktree, the child would dispatch again."""
    assert mc.worktree_argv(["tools/x.py", flag, "--isolation"]) == ["tools/x.py", "--isolation"]


def test_worktree_argv_keeps_flags_that_only_share_a_prefix():
    assert mc.worktree_argv(["tools/x.py", "--isolation", "--i"]) == ["tools/x.py", "--isolation", "--i"]


def test_an_abbreviated_flag_from_a_linked_worktree_runs_once_in_a_fresh_one(tmp_path):
    wt = _linked_wt_with_stub(tmp_path)
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in"], cwd=wt, env_extra={"STUB_RECORD": str(record)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(record.read_text())["argv"] == ["tools/plain.py"]


def test_a_child_never_dispatches_again_even_if_the_flag_reaches_it(tmp_path):
    """Backstop independent of argv parsing: the child env carries a marker naming the
    child's own tree, which is its REPO_ROOT."""
    wt = _linked_wt_with_stub(tmp_path)
    r = _run(["tools/plain.py", "--in-worktree", "--list"], cwd=wt,
             env_extra={mc.IN_WORKTREE_CHILD_ENV: str(wt)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["status"] == "ok"           # ran here, did not dispatch


@pytest.mark.parametrize("marker", ["1", "OTHER"])
def test_an_inherited_child_marker_for_another_tree_does_not_disable_the_flag(tmp_path, marker):
    """Codex 10272694f2 F1: a child's pytest run, and anything else it starts, inherits the
    marker. A bare marker made --in-worktree a silent no-op there, so a nested run from a
    linked worktree mutated that tree in place. Only a marker naming this REPO_ROOT counts."""
    wt = _linked_wt_with_stub(tmp_path)
    record = tmp_path / "record.json"
    value = str(tmp_path / "repo") if marker == "OTHER" else marker
    r = _run(["tools/plain.py", "--in-worktree"], cwd=wt,
             env_extra={"STUB_RECORD": str(record), mc.IN_WORKTREE_CHILD_ENV: value})
    assert r.returncode == 0, r.stdout + r.stderr
    assert record.exists(), "the flag was ignored: the run happened in the caller's tree"
    child = Path(json.loads(record.read_text())["cwd"]).resolve()
    assert child != wt.resolve()


def test_the_child_marker_names_the_new_worktree(tmp_path):
    wt = _linked_wt_with_stub(tmp_path)
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in-worktree"], cwd=wt,
             env_extra={"STUB_RECORD": str(record)})
    assert r.returncode == 0, r.stdout + r.stderr
    got = json.loads(record.read_text())
    assert Path(got["marker"]).resolve() == Path(got["cwd"]).resolve()


def test_a_stray_git_dir_does_not_change_which_head_the_worktree_is_made_from(tmp_path):
    """Grok 214344b883 F2: with GIT_DIR aimed at the main checkout, `git worktree add
    HEAD` used the main checkout's HEAD, not the caller's."""
    wt = _linked_wt_with_stub(tmp_path)
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in-worktree"], cwd=wt,
             env_extra={"STUB_RECORD": str(record),
                        "GIT_DIR": str(tmp_path / "repo" / ".git")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(record.read_text())["target_text"].endswith("# side\n")


# --- review round 4 (2026-10-27, runs 744/746) -------------------------------------------

def test_an_absolute_target_inside_the_repo_is_made_relative():
    """744.F1: an absolute path would send the worktree child back to the live file."""
    absolute = str(mc.REPO_ROOT / "tools" / "x.py")
    assert mc.worktree_argv([absolute, "--in-worktree"]) == ["tools/x.py"]


def test_absolute_tests_paths_are_made_relative_too():
    t = str(mc.REPO_ROOT / "tests" / "scripts" / "test_x.py")
    assert mc.worktree_argv(["tools/x.py", "--tests", t]) == \
        ["tools/x.py", "--tests", "tests/scripts/test_x.py"]


def test_an_absolute_path_outside_the_repo_is_refused():
    with pytest.raises(ValueError):
        mc.worktree_argv(["/tmp/elsewhere.py", "--in-worktree"])


def test_explicit_tests_are_inputs():
    import argparse
    """744.F2: --tests paths are checked for uncommitted changes like mapped ones."""
    assert mc.run_inputs(argparse.Namespace(target="tools/x.py", tests=["tests/a.py", "tests/b.py"])) \
        >= {"tests/a.py", "tests/b.py"}


# --- review round 5 (2026-10-27, runs 747/749) -------------------------------------------

def test_inputs_come_from_parsed_args_so_option_order_does_not_matter():
    """747.F1 / 749.F1: '--isolation tools/x.py' used to hide the target."""
    import argparse
    ns = argparse.Namespace(target=str(mc.REPO_ROOT / "tools" / "x.py"), tests=["tests/a.py"])
    assert {"tools/x.py", "tests/a.py"} <= mc.run_inputs(ns)


def test_a_dirty_input_outside_tools_and_tests_counts(tmp_path):
    """747.F2: the status check is not limited to tools/ and tests/."""
    repo = _git_repo(tmp_path)
    (repo / "docs" / "f.py").write_text("x = 2\n")
    assert mc.uncommitted_inputs(repo, only={"docs/f.py"}) == ["docs/f.py"]


def test_writing_the_target_deletes_only_its_cached_bytecode(tmp_path):
    """Each write of the target (every mutant, and the restore) drops that file's .pyc, so no
    earlier mutant's bytecode can be read for a later one. A test that starts a child with a
    fresh environment loses PYTHONDONTWRITEBYTECODE and writes the target's .pyc; CPython checks
    a .pyc only by (mtime, size), so a same-size mutant written in the same second used to run
    as the earlier mutant and score a false KILLED (2026-10-30, found during the gmail_fetch run)."""
    target = tmp_path / "tool.py"
    target.write_text("x = 1\n", encoding="utf-8")
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    import importlib.util
    plain = Path(importlib.util.cache_from_source(str(target)))
    opt1 = Path(importlib.util.cache_from_source(str(target), optimization=1))
    other = Path(importlib.util.cache_from_source(str(tmp_path / "other.py")))
    for p in (plain, opt1, other):
        p.write_bytes(b"stale")
    mc._write_owned(target, "x = 2\n")
    assert target.read_text(encoding="utf-8") == "x = 2\n"
    assert sorted(p.name for p in cache.iterdir()) == [other.name]


def test_a_target_name_with_glob_characters_deletes_only_its_own_bytecode(tmp_path):
    """The stem is matched as text, not as a glob pattern: 'a[b]' must not match 'ab'
    (Codex infra-1031 F2, P0, 2026-11-01)."""
    target = tmp_path / "a[b].py"
    target.write_text("x = 1\n", encoding="utf-8")
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    for name in ("a[b].cpython-314.pyc", "ab.cpython-314.pyc", "a[b]x.cpython-314.pyc"):
        (cache / name).write_bytes(b"stale")
    mc._write_owned(target, "x = 2\n")
    assert sorted(p.name for p in cache.iterdir()) == ["a[b]x.cpython-314.pyc", "ab.cpython-314.pyc"]


def test_writing_foo_keeps_the_bytecode_of_a_sibling_named_foo_dot_bar(tmp_path):
    """'foo.bar.py' is a different source whose cache file starts 'foo.'; only foo's own
    cache paths are deleted (Codex infra-1031 round 2 F1, P0, 2026-11-01)."""
    import importlib.util
    target = tmp_path / "foo.py"
    target.write_text("x = 1\n", encoding="utf-8")
    own = Path(importlib.util.cache_from_source(str(target)))
    sibling = Path(importlib.util.cache_from_source(str(tmp_path / "foo.bar.py")))
    own.parent.mkdir()
    own.write_bytes(b"stale")
    sibling.write_bytes(b"keep")
    mc._write_owned(target, "x = 2\n")
    assert not own.exists()
    assert sibling.exists()


def test_writing_the_target_without_a_cache_directory_is_fine(tmp_path):
    target = tmp_path / "tool.py"
    target.write_text("x = 1\n", encoding="utf-8")
    mc._write_owned(target, "x = 2\n")
    assert target.read_text(encoding="utf-8") == "x = 2\n"


# --- a root reached through a symlink (S5, 2026-11-25) ---------------------------------------
# --in-worktree makes its tree under tempfile.mkdtemp(), /var/folders/... on macOS, and /var
# is a symlink to /private/var. REPO_ROOT kept the /var spelling, pytest's cwd resolved to
# /private/var, and the /var test paths then sat outside pytest's rootdir, so
# tests/conftest.py never loaded: "Unknown pytest.mark.live_data", the LIVE-DATA-ABSENT skip
# never fired, and every whole-file baseline with a live_data test was red (S1, twice, 11-25).

_SKIP_CONFTEST = textwrap.dedent("""
    import pytest

    def pytest_configure(config):
        config.addinivalue_line("markers", "needs_owner_data: skipped here")

    def pytest_runtest_setup(item):
        if item.get_closest_marker("needs_owner_data"):
            pytest.skip("OWNER-DATA-ABSENT")
""")


def _symlinked_repo(tmp_path):
    real = tmp_path / "real" / "repo"
    (real / "tools").mkdir(parents=True)
    (real / "tests" / "scripts").mkdir(parents=True)
    (real / "tools" / "subject.py").write_text(
        "def classify(n):\n    if n > 0:\n        return 'pos'\n    return 'neg'\n", encoding="utf-8")
    (real / "tests" / "conftest.py").write_text(_SKIP_CONFTEST, encoding="utf-8")
    (real / "tests" / "scripts" / "test_subject.py").write_text(textwrap.dedent("""
        import sys
        from pathlib import Path
        import pytest
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
        from subject import classify

        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'

        @pytest.mark.needs_owner_data
        def test_owner_data(): raise AssertionError("conftest did not load: ran a skipped test")
    """), encoding="utf-8")
    # The shape that failed is a symlink at the TOP of the path (/var -> /private/var); a
    # symlink lower down still loads the conftest. So the fixture is reached through the
    # /var spelling of a /private/var tmp_path, which is where mkdtemp puts it on macOS.
    resolved = str(real.resolve())
    if not resolved.startswith("/private/var/") or not Path("/var").is_symlink():
        pytest.skip("needs macOS's /var -> /private/var symlink")
    return real, Path(resolved[len("/private"):])


def test_repo_root_is_resolved_when_reached_through_a_symlink(tmp_path):
    real, via_link = _symlinked_repo(tmp_path)
    env = {**os.environ, "MUTATION_REPO_ROOT": str(via_link)}
    p = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import mutation_check as m;"
                        " print(m.REPO_ROOT)", str(REPO_ROOT / "tools")],
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.stdout.strip() == str(real.resolve()), p.stderr


def test_a_symlinked_root_still_loads_tests_conftest(tmp_path):
    real, via_link = _symlinked_repo(tmp_path)
    r = _run([str(via_link / "tools" / "subject.py"),
              "--tests", str(via_link / "tests" / "scripts" / "test_subject.py")], cwd=via_link)
    assert r.stdout.strip().startswith("{"), (r.stdout[-800:], r.stderr[-1500:])
    d = json.loads(r.stdout)
    assert d.get("code") != "baseline_red", d
    assert d["status"] == "ok" and d["killed"] >= 1, d


def test_a_relative_target_is_read_against_the_repo_root_not_the_cwd(tmp_path):
    """A relative target or --tests path names a file in the repo, wherever the caller's
    shell is: the run starts in tools/ here, and still finds tools/subject.py."""
    src, t = _committed_fixture(tmp_path)
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE")}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT=str(tmp_path))
    r = subprocess.run([sys.executable, str(TOOL), "tools/subject.py", "--tests",
                        t.name, "--json"], capture_output=True, text=True,
                       cwd=str(tmp_path / "tools"), env=env, timeout=300)
    d = json.loads(r.stdout)
    assert d["status"] == "ok" and d["target"] == "tools/subject.py", (d, r.stderr[-500:])


# --- the --cache survives an --in-worktree run (S5, 2026-11-25) ------------------------------
# Every --in-worktree run reported cache hits 0: the cache lived in the temp worktree, deleted
# at exit, and the key hashed MUTATION_REPO_ROOT / MUTATION_IN_WORKTREE_CHILD, which name that
# per-run path. suite_record's second run would have re-measured all 159 mutants (~4.6 h).

def test_an_in_worktree_child_writes_its_cache_in_the_callers_tree(tmp_path):
    wt = _linked_wt_with_stub(tmp_path)
    stub = (wt / "tools" / "mutation_check.py")
    stub.write_text(_STUB.replace("'marker':", "'cache': os.environ.get('MUTATION_CACHE_DIR'),\n"
                                               "    'marker':"), encoding="utf-8")
    _git(wt, "commit", "-qam", "stub records the cache dir")
    record = tmp_path / "record.json"
    r = _run(["tools/plain.py", "--in-worktree", "--cache"], cwd=wt,
             env_extra={"STUB_RECORD": str(record)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(record.read_text())["cache"] == str(wt.resolve() / ".mutation-cache")


def test_a_cache_dir_the_caller_set_is_kept(tmp_path):
    wt = _linked_wt_with_stub(tmp_path)
    (wt / "tools" / "mutation_check.py").write_text(
        _STUB.replace("'marker':", "'cache': os.environ.get('MUTATION_CACHE_DIR'),\n    'marker':"),
        encoding="utf-8")
    _git(wt, "commit", "-qam", "stub records the cache dir")
    record, mine = tmp_path / "record.json", str(tmp_path / "my-cache")
    r = _run(["tools/plain.py", "--in-worktree", "--cache"], cwd=wt,
             env_extra={"STUB_RECORD": str(record), "MUTATION_CACHE_DIR": mine})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(record.read_text())["cache"] == mine


def test_the_env_fingerprint_does_not_see_which_temp_path_the_root_is(monkeypatch, tmp_path):
    """Two runs of one tree in two temp worktrees: the variables naming the KEYED root hash
    the same. Any other value of them still changes the fingerprint. The keyed root is the
    argument, not this process's REPO_ROOT (test_mutation_check_speed seeds a fixture tree's
    keys from this checkout)."""
    prints = []
    for name in ("one", "two"):
        root = (tmp_path / name).resolve()
        root.mkdir()
        monkeypatch.setenv("MUTATION_REPO_ROOT", str(root))
        # the marker carries the unresolved spelling run_in_worktree writes: on macOS the
        # temp worktree is /var/folders/..., a symlink to the resolved /private/var root
        spelled = str(root)
        if spelled.startswith("/private/var/") and Path("/var").is_symlink():
            spelled = spelled[len("/private"):]
        monkeypatch.setenv(mc.IN_WORKTREE_CHILD_ENV, spelled)
        prints.append(mc._env_fingerprint(root))
    assert prints[0] == prints[1]
    monkeypatch.setenv("MUTATION_REPO_ROOT", str(tmp_path / "elsewhere"))
    assert mc._env_fingerprint(root) != prints[1]


@pytest.mark.parametrize("flags, inherited", [([], None), (["--cache", "--no-cache"], None),
                                              ([], "caller-set")])
def test_without_the_cache_the_child_gets_no_cache_dir(tmp_path, flags, inherited):
    """Grok 11-25 s5b F1 (org ruling: fix in code). With the cache off the variable does
    nothing for the child, and it leaked into every nested test run, which made a test that
    expects the default fail under an --in-worktree run (a false baseline_red)."""
    wt = _linked_wt_with_stub(tmp_path)
    (wt / "tools" / "mutation_check.py").write_text(
        _STUB.replace("'marker':", "'cache': os.environ.get('MUTATION_CACHE_DIR'),\n    'marker':"),
        encoding="utf-8")
    _git(wt, "commit", "-qam", "stub records the cache dir")
    record = tmp_path / "record.json"
    extra = {"STUB_RECORD": str(record)}
    if inherited:   # a caller that set it (Codex 11-25 d220eeef F1): it must not pass through
        extra["MUTATION_CACHE_DIR"] = str(tmp_path / inherited)
    r = _run(["tools/plain.py", "--in-worktree", *flags], cwd=wt, env_extra=extra)
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(record.read_text())["cache"] is None


# --- SIGTERM to an --in-worktree parent reaches the child, and the worktree is removed -------
# S5, 2026-11-25: stopping a parent with SIGTERM ended only the parent. The child kept
# mutating in the temp worktree and the parent's cleanup (worktree remove + prune) never
# ran; the worktree was removed by hand.

_SIGNAL_STUB = (
    "import json, os, signal, sys, time\nfrom pathlib import Path\n"
    "rec = Path(os.environ['STUB_RECORD'])\n"
    "def got(sig, frame):\n"
    "    rec.write_text(json.dumps({'signal': signal.Signals(sig).name, 'cwd': os.getcwd()}))\n"
    "    sys.exit(0)\n"
    "signal.signal(signal.SIGTERM, got)\n"
    "Path(os.environ['STUB_READY']).write_text(os.getcwd())\n"
    "time.sleep(60)\n")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_to_the_in_worktree_parent_reaches_the_child_and_the_worktree_goes(tmp_path, sig):
    wt = _linked_wt_with_stub(tmp_path)
    (wt / "tools" / "mutation_check.py").write_text(
        _SIGNAL_STUB.replace("signal.signal(signal.SIGTERM, got)",
                             "signal.signal(signal.SIGTERM, got)\nsignal.signal(signal.SIGINT, got)"),
        encoding="utf-8")
    _git(wt, "commit", "-qam", "signal stub")
    record, ready = tmp_path / "record.json", tmp_path / "ready.txt"
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE",
                        "MUTATION_CACHE_DIR")}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT=str(wt),
               STUB_RECORD=str(record), STUB_READY=str(ready))
    parent = subprocess.Popen([sys.executable, str(TOOL), "tools/plain.py", "--in-worktree"],
                              cwd=str(wt), env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.time() + 30
        while not ready.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert ready.exists(), "the child never started"
        child_wt = Path(ready.read_text())
        parent.send_signal(sig)
        parent.wait(timeout=30)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=10)
    assert record.exists(), "the child never received the signal: it was left running"
    assert json.loads(record.read_text())["signal"] == sig.name
    assert not child_wt.exists(), "the temp worktree was left behind"
    listed = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=str(wt),
                            capture_output=True, text=True).stdout
    assert str(child_wt.resolve()) not in listed and str(child_wt) not in listed


def test_the_in_worktree_child_runs_in_its_own_session(monkeypatch, tmp_path):
    """A terminal Ctrl-C reaches the parent's process group; the child must get the
    signal once, by forwarding, not twice."""
    seen = {}

    class _P:
        def __init__(self, cmd, **kw):
            seen.update(kw)

        def wait(self):
            return 0
    monkeypatch.setattr(mc.subprocess, "Popen", _P)
    assert mc._run_forwarding_signals(["x"], cwd=str(tmp_path), env={}) == 0
    assert seen.get("start_new_session") is True


def test_the_forwarding_handlers_are_put_back(monkeypatch, tmp_path):
    before = {s: signal.getsignal(s) for s in mc._FORWARDED_SIGNALS}

    class _P:
        def __init__(self, cmd, **kw):
            pass

        def wait(self):
            return 3
    monkeypatch.setattr(mc.subprocess, "Popen", _P)
    assert mc._run_forwarding_signals(["x"], cwd=str(tmp_path), env={}) == 3
    assert {s: signal.getsignal(s) for s in mc._FORWARDED_SIGNALS} == before


# --- allowlist keys are unique per site (S1's finding; org: no deferral) ------------------
# The key is path::func::OP::sha1(stripped line)[:8], so identical lines with the same
# operator in one function shared a key, and one allowlist entry hid a second, unreviewed
# mutant (two `sys.exit(0)` in one main, 2026-11-23). Occurrence 1 keeps today's key, so
# no existing entry changes meaning; occurrences 2+ get ".N" on the hash part.

_TWIN = textwrap.dedent("""\
    import sys


    def main(argv):
        if not argv:
            sys.exit(0)
        if argv[0] == "x":
            return 1
        sys.exit(0)
""")


def _twin_keys(tmp_path):
    import ast
    tree = ast.parse(_TWIN)
    points = mc.enumerate_mutants(tree)
    return points, mc.unique_keys("tools/twin.py", tree, _TWIN.splitlines(), points)


def test_identical_lines_in_one_function_get_distinct_keys(tmp_path):
    points, keys = _twin_keys(tmp_path)
    exits = sorted((ln, col, op) for ln, col, op in points if op == "DROP_CALL")
    assert [ln for ln, _, _ in exits] == [6, 9]
    k6, k9 = keys[exits[0]], keys[exits[1]]
    assert k6 != k9
    assert k6 == mc.mutant_key("tools/twin.py", "main", "DROP_CALL", "        sys.exit(0)")
    assert k9 == k6 + ".2"
    assert len(set(keys.values())) == len(points)


def test_a_key_with_no_twin_is_unchanged(tmp_path):
    import ast
    points, keys = _twin_keys(tmp_path)
    tree = ast.parse(_TWIN)
    lines = _TWIN.splitlines()
    plain = [p for p in points if p[0] == 7]          # `if argv[0] == "x":` is unique
    assert plain
    for ln, col, op in plain:
        assert keys[(ln, col, op)] == mc.mutant_key(
            "tools/twin.py", mc.enclosing_function(tree, ln), op, lines[ln - 1])


def test_list_reports_each_mutants_occurrence(tmp_path):
    (tmp_path / "tools").mkdir()
    src = tmp_path / "tools" / "twin.py"
    src.write_text(_TWIN, encoding="utf-8")
    t = tmp_path / "test_twin.py"
    t.write_text(f"import sys; sys.path.insert(0, r'{tmp_path / 'tools'}')\n"
                 "import twin\ndef test_x(): assert twin.main(['x']) == 1\n", encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--list", "--whole-file"], cwd=tmp_path)
    cat = json.loads(r.stdout)["catalog"]
    exits = [e for e in cat if e["op"] == "DROP_CALL"]
    assert sorted((e["line"], e["key_occurrence"]) for e in exits) == [(6, 1), (9, 2)]
    assert len({e["key"] for e in cat}) == len(cat)


def test_an_existing_entry_covers_occurrence_1_only_and_the_twin_surfaces(tmp_path):
    """The migration: an entry written under today's key keeps covering occurrence 1, and
    the twin it used to hide is now a survivor to review."""
    (tmp_path / "tools").mkdir()
    src = tmp_path / "tools" / "twin.py"
    src.write_text(_TWIN, encoding="utf-8")
    t = tmp_path / "test_twin.py"
    t.write_text(f"import sys; sys.path.insert(0, r'{tmp_path / 'tools'}')\n"
                 "import twin\ndef test_x(): assert twin.main(['x']) == 1\n", encoding="utf-8")
    old_key = mc.mutant_key("tools/twin.py", "main", "DROP_CALL", "        sys.exit(0)")
    (tmp_path / "tools" / "mutation-allow.json").write_text(
        json.dumps({old_key: "EQUIVALENT: a placeholder reason for this fixture."}),
        encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--whole-file", "--json"], cwd=tmp_path)
    d = json.loads(r.stdout)
    allowed = {a["key"] if isinstance(a, dict) else a for a in d["allowlisted_detail"]} \
        if isinstance(d.get("allowlisted_detail"), list) else set(d.get("allowlisted_detail") or {})
    survivors = {s["key"] for s in d["survivors"]}
    assert old_key in allowed, d.get("allowlisted_detail")
    assert old_key + ".2" in survivors, survivors


def test_a_signal_that_lands_before_the_child_exists_is_forwarded_once_it_does(monkeypatch, tmp_path):
    """Codex 11-25 s5c F2: the handlers went in after Popen, so a signal in that window
    killed the parent with no forwarding and no worktree cleanup."""
    sent = []

    class _P:
        def __init__(self, cmd, **kw):
            # the signal arrives while Popen is still starting the child
            signal.raise_signal(signal.SIGTERM)

        def send_signal(self, sig):
            sent.append(sig)

        def wait(self):
            return 0
    monkeypatch.setattr(mc.subprocess, "Popen", _P)
    assert mc._run_forwarding_signals(["x"], cwd=str(tmp_path), env={}) == 0
    assert sent == [signal.SIGTERM]


# --- the ".N" keys and allowlist_write's precedent check: s5c depends on s2c ---------------
# Org b7, 2026-11-25, on Codex 11-25 s5c F1 (P0): occurrence N >= 2 keys carry ".N", and
# allowlist_write's NOT EQUIVALENT precedent lookup must read "db837ff3.2" as "db837ff3", or
# an occurrence-2 EQUIVALENT claim skips its precedent. The strip is on s2c (c5382da8);
# landing constraint s2c before s5c. RED on s5c alone, GREEN on the merged tree. Lives here,
# not in test_allowlist_write_precedent.py, because s2c appends to that file too.

_PRECEDENT = "tools/check_draft_voice.py::main::DROP_CALL::db837ff3"
_SAME_SHAPE = "tools/check_draft_pleasantry.py::main::DROP_CALL::db837ff3"


def _aw():
    import importlib
    return importlib.import_module("allowlist_write")


def test_an_occurrence_suffixed_key_meets_its_unsuffixed_precedent():
    data = {_PRECEDENT: "NOT EQUIVALENT: real survivor (placeholder)."}
    assert _aw().not_equivalent_precedents(data, _SAME_SHAPE + ".2") == [_PRECEDENT]


def test_an_unsuffixed_claim_meets_an_occurrence_suffixed_precedent():
    data = {_PRECEDENT + ".2": "NOT EQUIVALENT: real survivor (placeholder)."}
    assert _aw().not_equivalent_precedents(data, _SAME_SHAPE) == [_PRECEDENT + ".2"]


# --- a target outside the checkout (drain-1203) -------------------------------------------
# Friction row 2026-08-31..2026-10-23 (5 fires): a skill script under the home directory
# crashed the tool with a bare ValueError from relative_to(REPO_ROOT), so a caller parsing
# stdout got a traceback instead of the JSON error contract.

@pytest.mark.parametrize("extra", [["--list"], []])
def test_target_outside_repo_is_a_json_refusal(tmp_path, extra):
    outside = tmp_path / "outside_tool.py"
    outside.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    r = _run([str(outside), *extra])
    assert r.returncode == 1, r.stderr[-600:]
    d = json.loads(r.stdout)
    assert d["status"] == "error" and d["code"] == "target_outside_repo"
    assert str(outside.resolve()) in d["message"] or str(outside) in d["message"]
    assert "Traceback" not in r.stderr
    assert outside.read_text(encoding="utf-8") == "def f(x):\n    return x + 1\n"


def test_target_inside_repo_is_not_refused_as_outside(tmp_path):
    """In a throwaway root: a sweep runs this test, and --list on the checkout the sweep
    reads is refused (live_review_refusal)."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    inside = tmp_path / "tools" / "inside.py"
    inside.write_text("def g(x):\n    return x - 1\n", encoding="utf-8")
    (tmp_path / "tests" / "scripts" / "test_inside.py").write_text(
        "from inside import g\ndef test_g():\n    assert g(1) == 0\n", encoding="utf-8")
    r = _run([str(inside), "--list"], env_extra={"MUTATION_REPO_ROOT": str(tmp_path)})
    assert r.returncode == 0, r.stdout[-600:]
    assert json.loads(r.stdout)["status"] == "ok"


def test_an_in_checkout_symlink_to_an_outside_file_is_refused(tmp_path):
    """Codex 2336.F2: the lexical path is under the root; the file it reaches is not. The
    root is a throwaway (MUTATION_REPO_ROOT), so the real tree never holds the link."""
    root = tmp_path / "root"
    (root / "tools").mkdir(parents=True)
    outside = tmp_path / "outside_target.py"
    outside.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    (root / "tools" / "link.py").symlink_to(outside)
    (root / "tools" / "inside.py").write_text("def g(x):\n    return x - 1\n", encoding="utf-8")
    (root / "tools" / "inside_link.py").symlink_to(root / "tools" / "inside.py")
    env = {"MUTATION_REPO_ROOT": str(root)}
    r = _run([str(root / "tools" / "link.py"), "--list"], env_extra=env)
    assert r.returncode == 1, r.stdout[-600:]
    assert json.loads(r.stdout)["code"] == "target_outside_repo"
    assert outside.read_text(encoding="utf-8") == "def f(x):\n    return x + 1\n"
    # A link that stays inside the root is not refused as outside.
    r = _run([str(root / "tools" / "inside_link.py"), "--list"], env_extra=env)
    assert "target_outside_repo" not in r.stdout, r.stdout[-600:]


# --- C3 (120426 ready-by-morning design, R2): a test file never run alone fails the run ---
# One row per spelling of the isolation result. Before C3 only isolation_failures counted,
# so a run whose isolation pass timed out or was refused exited 0.

@pytest.mark.parametrize("result,fails", [
    ({}, False),                                            # --isolation not given
    ({"isolation_failures": []}, False),                    # measured, all pass alone
    ({"isolation_failures": ["t.py"]}, True),               # fails alone
    ({"isolation_failures": [], "isolation_timed_out": ["t.py"]}, True),
    ({"isolation_failures": [], "isolation_refused": ["t.py"]}, True),
    ({"isolation_failures": [], "isolation_timed_out": [], "isolation_refused": []}, False),
    ({"isolation_failures": [], "isolation_timed_out": ["a.py"],
      "isolation_refused": ["b.py"]}, True),
    ({"isolation_failures": ["a.py"], "isolation_refused": ["b.py"]}, True),
])
def test_isolation_hard_fail_table(result, fails):
    assert mc.isolation_hard_fail(result) is fails


# (limit, hang) in seconds for the runs below. Every pytest child must finish inside the limit
# on a loaded machine: at 4 s the baseline timed out while other suites ran (2026-12-22). Only
# the mode that tests the hang waits its limit out, so only that one is kept short.
ISOLATION_LIMITS = {"clean": (120, 0), "refused": (120, 0), "timed_out": (20, 600)}


def _isolation_timeout(mode):
    return ["--timeout", str(ISOLATION_LIMITS[mode][0])]


def _killing_tiny_repo(tmp_path, mode="clean"):
    """_tiny_repo whose test kills every mutant, with the real conftest, so the only thing
    that can make the run exit 2 is the isolation pass. `mode` is a key of ISOLATION_LIMITS;
    run the tool with _isolation_timeout(mode)."""
    hang = ISOLATION_LIMITS[mode][1]
    tool = _tiny_repo(tmp_path)
    body = ("import os, time\nimport sample_tool\n\n\ndef test_f():\n"
            + (f"    if not os.environ.get('MUTATION_CHECK_ACTIVE'):\n        time.sleep({hang})\n"
               if hang else "")
            + "    assert sample_tool.f(2) is True\n    assert sample_tool.f(1) is False\n"
            "    assert sample_tool.f(0) is False\n")
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(body, encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    return tool


@pytest.mark.parametrize("mode,rc,status", [
    ("clean", 0, "ok"),                        # control: no survivor, isolation measured
    ("timed_out", 2, "isolation_unmeasured"),  # the file hangs when run alone
    ("refused", 2, "isolation_unmeasured"),    # conftest refused to run the file alone
])
def test_an_unmeasured_isolation_pass_fails_the_run(tmp_path, mode, rc, status):
    tool = _killing_tiny_repo(tmp_path, mode)
    store = tmp_path / "_bakstore"
    if mode == "refused":
        # A sibling's stranded backup in the shared store: conftest refuses (exit 3) for
        # every run without MUTATION_CHECK_ACTIVE, i.e. only the isolation pass.
        other = tmp_path / "tools" / "other.py"
        other.write_text("X = 1\n", encoding="utf-8")
        import conftest_guard as _g
        old = os.environ.get("MUTATION_BACKUP_DIR")
        os.environ["MUTATION_BACKUP_DIR"] = str(store)
        try:
            bak = _g.backup_path(other)
        finally:
            if old is None:
                os.environ.pop("MUTATION_BACKUP_DIR", None)
            else:
                os.environ["MUTATION_BACKUP_DIR"] = old
        bak.parent.mkdir(parents=True, exist_ok=True)
        bak.write_text("X = 1\n", encoding="utf-8")
    r = _run([str(tool), "--isolation", "--json", *_isolation_timeout(mode)], cwd=tmp_path,
             env_extra={"MUTATION_BACKUP_DIR": str(store)})
    d = json.loads(r.stdout)
    assert d["survived"] == 0 and not d.get("timed_out"), d
    assert d["isolation_failures"] == []
    assert d["status"] == status
    assert r.returncode == rc, d
