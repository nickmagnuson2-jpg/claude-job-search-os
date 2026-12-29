"""The cross-model verification gate: what qualifies, and what a waiver costs.

WHY THIS FILE EXISTS
--------------------
2026-09-02, Nick: "I want to make sure that for all of these important things we run
codex as a verification." That was recorded as a DECISION and, by the repo's own
enforcement rule, decisions converted at zero: the next day's three P0 fixes were
verified only because he asked again, in a message. Prose is not a tier.

2026-09-03, Nick, on why this must not become a checkbox: "As long as it's always
something I need to think about whether or not I want to have codex run a validation,
then that's how it doesn't become theater." So the waiver is deliberately a separate
conscious act (an env var on the push), never a default value in a file, and it is
RECORDED rather than silent.

The gate fires at PUSH, not commit: pushing is the outward act, it is where the PII
gate already makes him stop, and commits are far too frequent to carry a judgement call.
"""
import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools import cross_model_gate as g  # noqa: E402


# --- what qualifies -----------------------------------------------------------

@pytest.mark.parametrize("path", [
    "output/analysis/090226-NEXT-SESSION-HANDOFF.md",
    "output/analysis/090226-role-pipeline-build-log.md",
    "output/analysis/090226-job-search-fire-hose-implementation-plan.md",
])
def test_governed_documents_qualify(path):
    """A handoff, a build log and a plan are exactly the artifacts a wrong call
    propagates from."""
    assert g.qualifies([(path, 5, 0)]).qualified is True


def test_a_large_code_change_qualifies_even_with_no_document():
    """The most valuable Codex run so far was on COMMITTED CODE, not a plan. A gate
    that only guards planning docs would have missed the drain fixes entirely."""
    v = g.qualifies([("tools/career_scanner/scanner.py", 200, 40)])
    assert v.qualified is True
    assert "tools/career_scanner/scanner.py" in v.reason


def test_a_wired_hook_qualifies_at_any_size():
    """A one-line change to a hook that BLOCKS can disable the guard entirely. Size is
    the wrong measure for these."""
    v = g.qualifies([("tools/check_public_pii.py", 1, 1)])
    assert v.qualified is True
    assert "hook" in v.reason.lower()


def test_a_small_ordinary_code_change_does_not_qualify():
    """Guard on the guard: if everything qualifies, the waiver becomes reflex and the
    gate is theatre. That is the failure mode this whole design is avoiding."""
    assert g.qualifies([("tools/friction_log.py", 4, 1)]).qualified is False


def test_docs_and_tests_alone_do_not_qualify():
    assert g.qualifies([("docs/usage.md", 300, 12),
                        ("tests/scripts/test_dedup.py", 90, 3)]).qualified is False


def test_many_small_code_edits_add_up():
    """Ten files at nine lines each is a large change wearing a disguise."""
    changes = [(f"tools/t{i}.py", 9, 2) for i in range(10)]
    assert g.qualifies(changes).qualified is True


# --- the ledger ---------------------------------------------------------------

def _row(tmp_path, **kw):
    row = {"recorded": "2026-09-03T10:00:00+00:00", "target": "the drain fixes",
           "report": "output/analysis/090326-codex-drain.md",
           "paths": ["tools/career_scanner/scanner.py"],
           "findings": [], "waived": False}
    row.update(kw)
    p = g.ledger_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def test_a_qualifying_push_with_no_verification_is_blocked(tmp_path):
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True
    assert "codex_verify" in v.message


def test_a_verification_covering_the_changed_path_clears_the_gate(tmp_path):
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is False


def test_a_verification_of_an_unrelated_path_does_not_clear_the_gate(tmp_path):
    """Otherwise one old run licenses every future push -- the shape that lets a stale
    green stand in for a real check."""
    _row(tmp_path, paths=["tools/todo_write.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True


def test_a_verification_older_than_the_work_does_not_count(tmp_path):
    """Verifying code and THEN changing it is not verification."""
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00",
         paths=["tools/career_scanner/scanner.py"])
    since = time.mktime(time.strptime("2026-09-02", "%Y-%m-%d"))
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=since)
    assert v.blocked is True
    assert "older" in v.message.lower()


def test_a_non_qualifying_push_is_never_blocked(tmp_path):
    assert g.check(tmp_path, [("docs/usage.md", 3, 0)], since=0).blocked is False


def test_a_missing_ledger_blocks_rather_than_passes(tmp_path):
    """Fail CLOSED. A guard whose state file is absent must not read as satisfied --
    that is the false-zero defect wearing a different hat."""
    v = g.check(tmp_path / "fresh", [("tools/career_scanner/scanner.py", 200, 40)],
                since=0)
    assert v.blocked is True


def test_a_corrupt_ledger_blocks_rather_than_passes(tmp_path):
    p = g.ledger_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json\n", encoding="utf-8")
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True


# --- the waiver ---------------------------------------------------------------

def test_the_waiver_is_recorded_not_silent(tmp_path):
    """Nick's condition for this not being theatre is that a waiver is a thing he
    thinks about. A waiver nobody can count afterwards is a thing he stops thinking
    about."""
    g.record_waiver(tmp_path, ["tools/career_scanner/scanner.py"], "hotfix, 1 line")
    rows = g.read_ledger(tmp_path)
    assert len(rows) == 1 and rows[0]["waived"] is True
    assert rows[0]["reason"] == "hotfix, 1 line"


def test_a_waiver_does_not_clear_a_LATER_push(tmp_path):
    """One waiver waives one push, not the habit."""
    g.record_waiver(tmp_path, ["tools/career_scanner/scanner.py"], "hotfix")
    later = time.time() + 60
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=later)
    assert v.blocked is True


def test_waivers_are_countable(tmp_path):
    """/standup surfaces the count. Drift you can see is drift you can correct."""
    for i in range(3):
        g.record_waiver(tmp_path, [f"tools/t{i}.py"], "no time")
    _row(tmp_path)
    assert g.waiver_count(tmp_path) == 3


# --- findings must not be write-only ------------------------------------------

def test_open_findings_are_reported(tmp_path):
    """THE 2026-09-02 DRAIN LESSON, applied to this tool before it can repeat it. A
    Codex report written to output/analysis/ and read by nobody is the same defect in
    a new costume: producer healthy, consumer pointing elsewhere, no error anywhere."""
    _row(tmp_path, findings=[{"id": "F1", "summary": "ack races a scan",
                              "disposition": None},
                             {"id": "F2", "summary": "unbounded pending",
                              "disposition": "parked: needs a design change"}])
    openf = g.open_findings(tmp_path)
    assert [f["id"] for f in openf] == ["F1"], "a dispositioned finding is not open"


def test_a_finding_with_an_empty_disposition_is_still_open(tmp_path):
    _row(tmp_path, findings=[{"id": "F1", "summary": "x", "disposition": "  "}])
    assert len(g.open_findings(tmp_path)) == 1


# --- the /standup consumer ----------------------------------------------------

def test_a_quiet_ledger_renders_nothing(tmp_path):
    """Same rule as the role queue: a daily '0 findings' line trains the reader to
    skip the section, which is how the original defect stayed invisible."""
    _row(tmp_path)
    assert g.summary(tmp_path) == ""


def test_open_findings_are_rendered_most_severe_first(tmp_path):
    _row(tmp_path, findings=[
        {"id": "F1", "severity": "P2", "summary": "cosmetic", "disposition": None},
        {"id": "F2", "severity": "P0", "summary": "data loss", "disposition": None},
    ])
    out = g.summary(tmp_path)
    assert out.index("data loss") < out.index("cosmetic")
    assert "2 open cross-model finding" in out


def test_waivers_are_surfaced_even_with_no_findings(tmp_path):
    """The count is the whole anti-theatre mechanism. Nick's condition was that
    skipping stays a conscious act; a waiver nobody ever sees is not one."""
    g.record_waiver(tmp_path, ["tools/x.py"], "no time")
    out = g.summary(tmp_path)
    assert "1 cross-model waiver" in out
    assert "routed around" in out


def test_the_standup_skill_actually_reads_the_ledger():
    """The 2026-09-02 defect restated: a healthy producer and a consumer pointing
    somewhere else, with no error anywhere. Pin the wiring, not just the function."""
    skill = REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md"
    if not skill.is_file():
        pytest.skip("standup SKILL.md not present")
    text = skill.read_text(encoding="utf-8")
    assert "cross_model_gate" in text, (
        "/standup never reads the cross-model ledger, so findings reach nobody")
    assert "waiver" in text.lower()


# ---------------------------------------------------------------------------
# THE CLI IS THE ENFORCEMENT PATH. The git hook shells into main(); if main() is
# broken the hook exits 0 and the gate silently stops gating -- a guard that reports
# success while checking nothing, which is the worst failure shape this repo has.
# Everything above calls the functions directly and survives deleting main() entirely.
# ---------------------------------------------------------------------------

def _cli(tmp_path, numstat, env_extra=None, since="0"):
    import subprocess
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "cross_model_gate.py"),
         "--repo-root", str(tmp_path), "--since", since],
        input=numstat, capture_output=True, text=True, env=env)


def test_cli_exits_2_on_a_qualifying_unverified_push(tmp_path):
    """Exit 2 is the block. Exit 0 here would mean the hook waves it through."""
    r = _cli(tmp_path, "200\t40\ttools/career_scanner/scanner.py\n")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "BLOCKED" in r.stderr and "codex_verify.py" in r.stderr


def test_cli_exits_0_on_a_non_qualifying_push(tmp_path):
    r = _cli(tmp_path, "3\t0\tdocs/usage.md\n")
    assert r.returncode == 0, r.stdout + r.stderr


def test_cli_exits_0_and_RECORDS_when_waived(tmp_path):
    r = _cli(tmp_path, "200\t40\ttools/career_scanner/scanner.py\n",
             {"CODEX_VERIFY_WAIVE": "hotfix for a live outage"})
    assert r.returncode == 0
    assert "WAIVED" in r.stderr
    rows = g.read_ledger(tmp_path)
    assert len(rows) == 1 and rows[0]["reason"] == "hotfix for a live outage"


def test_cli_does_not_record_a_waiver_for_a_push_that_never_qualified(tmp_path):
    """Otherwise the waiver count inflates with pushes the gate would have passed
    anyway, and the number stops meaning 'times I skipped a real check'."""
    r = _cli(tmp_path, "3\t0\tdocs/usage.md\n", {"CODEX_VERIFY_WAIVE": "reflex"})
    assert r.returncode == 0
    assert g.read_ledger(tmp_path) == []


def test_cli_ignores_malformed_numstat_lines(tmp_path):
    """git emits binary files as `-\t-\tpath`. A crash here blocks every push."""
    r = _cli(tmp_path, "-\t-\tassets/logo.png\ngarbage\n\n3\t0\tdocs/usage.md\n")
    assert r.returncode == 0, r.stdout + r.stderr


def test_cli_counts_a_binary_file_as_zero_lines_not_a_crash(tmp_path):
    r = _cli(tmp_path, "-\t-\ttools/blob.py\n")
    assert r.returncode == 0


def test_cli_blocks_when_the_only_record_predates_the_work(tmp_path):
    import time
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00",
         paths=["tools/career_scanner/scanner.py"])
    since = str(time.mktime(time.strptime("2026-09-02", "%Y-%m-%d")))
    r = _cli(tmp_path, "200\t40\ttools/career_scanner/scanner.py\n", since=since)
    assert r.returncode == 2
    assert "older" in r.stderr.lower()


def test_the_installed_hook_actually_invokes_the_gate():
    """Pin the WIRING. tools/hooks/ is tracked but .git/hooks/ is not, and this repo
    has already shipped a tracked guard whose hook was never installed, leaving a fresh
    clone with no push-time gate at all."""
    hook = REPO_ROOT / "tools" / "hooks" / "pre-push"
    assert hook.is_file()
    text = hook.read_text(encoding="utf-8")
    assert "cross_model_gate.py" in text, "pre-push never calls the cross-model gate"
    assert "prepush_pii_guard.py" in text, "the PII gate was dropped from pre-push"
    assert "CODEX_VERIFY_WAIVE" in text


# --- ledger robustness (surviving-mutant coverage) ----------------------------

def test_blank_lines_in_the_ledger_are_skipped(tmp_path):
    p = g.ledger_path(tmp_path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('\n\n{"waived": true}\n\n', encoding="utf-8")
    assert len(g.read_ledger(tmp_path)) == 1


def test_a_non_object_ledger_row_is_ignored_not_crashed_on(tmp_path):
    p = g.ledger_path(tmp_path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('[1,2,3]\n"a string"\n{"waived": true}\n', encoding="utf-8")
    assert len(g.read_ledger(tmp_path)) == 1


def test_append_row_returns_where_it_wrote(tmp_path):
    assert g.append_row(tmp_path, {"waived": False}) == g.ledger_path(tmp_path)


def test_a_non_object_finding_is_ignored(tmp_path):
    _row(tmp_path, findings=["not a dict", {"id": "F1", "summary": "real",
                                            "disposition": None}])
    assert [f["id"] for f in g.open_findings(tmp_path)] == ["F1"]


def test_no_waiver_text_when_there_are_none(tmp_path):
    """Rendering '0 waivers' every morning is how a number stops being read."""
    _row(tmp_path, findings=[{"id": "F1", "summary": "x", "disposition": None}])
    assert "waiver" not in g.summary(tmp_path).lower()


@pytest.mark.parametrize("stamp", [None, 12345, "", "last Tuesday", []])
def test_an_unusable_recorded_timestamp_does_not_clear_the_gate_by_accident(tmp_path,
                                                                           stamp):
    """A row whose timestamp cannot be read must not be treated as fresh enough to
    license a push; nor may it crash the hook.

    THIS ASSERTION WAS `isinstance(v.blocked, bool)` UNTIL 2026-09-06, which passes
    whether the gate blocks or clears. The test carried the name of the guarantee and
    enforced nothing, while the code it named did in fact fail open: check() marked a
    row stale only `if recorded is not None`, so an unreadable stamp skipped the
    staleness branch entirely and fell through to clear. A vacuous assertion is worse
    than no test, because the name is read as coverage.
    """
    _row(tmp_path, recorded=stamp, paths=["tools/career_scanner/scanner.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True
    assert "unreadable timestamp" in v.message


def test_a_naive_timestamp_is_read_as_utc(tmp_path):
    """The writer emits tz-aware, but a hand-edited row may not, and comparing a naive
    stamp against an epoch would raise."""
    _row(tmp_path, recorded="2026-09-03T10:00:00",
         paths=["tools/career_scanner/scanner.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is False


def test_a_naive_timestamp_is_read_as_UTC_not_local_time(tmp_path):
    """An 8-hour misreading is enough to accept a verification that predates the work,
    or reject one that does not. `since` here sits between the UTC and local readings
    of the same stamp, so only a UTC reading clears the gate."""
    import datetime as dt
    naive = "2026-09-03T12:00:00"
    utc_ts = dt.datetime(2026, 9, 3, 12, tzinfo=dt.timezone.utc).timestamp()
    local_ts = dt.datetime(2026, 9, 3, 12).timestamp()
    if abs(utc_ts - local_ts) < 3600:
        pytest.skip("machine runs in UTC; the two readings coincide")
    _row(tmp_path, recorded=naive, paths=["tools/career_scanner/scanner.py"])
    since = min(utc_ts, local_ts) + 60
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=since)
    assert v.blocked is (utc_ts < since)


def test_the_suggested_command_names_the_paths_that_TRIGGERED_the_block(tmp_path):
    """Offering the alphabetically-first file (a .gitignore edit) instead of the
    600-line code change makes the remedy read as boilerplate, and a remedy nobody
    follows is a gate nobody passes honestly."""
    v = g.check(tmp_path, [(".gitignore", 2, 0),
                           ("tools/codex_verify.py", 300, 4),
                           ("tools/cross_model_gate.py", 290, 10)], since=0)
    assert v.blocked is True
    line = [l for l in v.message.splitlines() if "--paths" in l][0]
    assert "tools/codex_verify.py" in line
    assert ".gitignore" not in line


def test_the_biggest_offender_is_named_first(tmp_path):
    v = g.check(tmp_path, [("tools/small.py", 10, 0),
                           ("tools/huge.py", 500, 0)], since=0)
    line = [l for l in v.message.splitlines() if "--paths" in l][0]
    assert line.index("tools/huge.py") < line.index("tools/small.py")


def test_the_hook_bounds_freshness_by_the_NEWEST_commit_pushed(tmp_path):
    """Codex's P0 on this gate, 2026-09-03, confirmed with real numbers: the hook was
    passing the BASE commit's time, so a verification recorded before the work was
    written still cleared it. The bound must be the newest commit in the range."""
    hook = (REPO_ROOT / "tools" / "hooks" / "pre-push").read_text(encoding="utf-8")
    assert 'git log -1 --format=%ct "$head"' in hook
    assert 'since_ref' not in hook, "the base-commit freshness bound is back"


def test_a_verification_predating_the_newest_work_is_rejected(tmp_path):
    """The property the hook fix exists to give. Stated at the gate, not just the shell,
    so it survives a rewrite of either."""
    import datetime as dt
    verified = dt.datetime(2026, 9, 3, 8, 0, tzinfo=dt.timezone.utc)
    work_committed = dt.datetime(2026, 9, 3, 9, 55, tzinfo=dt.timezone.utc)
    _row(tmp_path, recorded=verified.isoformat(),
         paths=["tools/career_scanner/scanner.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                since=work_committed.timestamp())
    assert v.blocked is True, "code written after its verification was let through"


# --- F3, F5, F7: the three fail-OPEN defects, fixed 2026-09-06 ------------------
# Every failure mode this gate had pointed the same way: it CLEARED a push it should
# have blocked. None of them ever blocked wrongly. A gate whose only failure direction
# is permissive is not a gate, so these tests all assert on the blocking direction.

def _multi(tmp_path, *paths, **kw):
    """A push that qualifies on breadth, so `triggers` holds every path."""
    return [(p, 20, 5) for p in paths]


# F3 -- coverage is per-path, not per-push.

def test_a_row_covering_ONE_triggering_path_does_not_clear_the_others(tmp_path):
    """The whole F3 defect in one test: before 2026-09-06 a row naming a single path
    cleared an arbitrarily large push that the review never saw."""
    _row(tmp_path, paths=["tools/a.py"])
    changes = _multi(tmp_path, *[f"tools/{c}.py" for c in "abcdef"])
    v = g.check(tmp_path, changes, since=0)
    assert v.blocked is True
    assert "tools/b.py" in v.message
    assert "Uncovered" in v.message


def test_coverage_accumulates_across_rows(tmp_path):
    """Two focused reviews must together clear a push spanning both. Otherwise the fix
    for F3 forces one giant review, which is the payload size the wrapper caps."""
    names = [f"tools/{c}.py" for c in "abcdef"]
    _row(tmp_path, paths=names[:3])
    _row(tmp_path, paths=names[3:])
    assert g.check(tmp_path, _multi(tmp_path, *names), since=0).blocked is False


def test_only_the_TRIGGERING_paths_need_coverage(tmp_path):
    """A push that qualifies because of a hook must not also demand a review of the
    unrelated README that rode along.

    Two rows, two FAMILIES: this is a tier-3 path and tier 3 has demanded two
    independent models since grok was wired 2026-09-07. The assertion under test is
    which PATHS need coverage, so the model count is satisfied deliberately rather than
    left to make the test fail for an unrelated reason."""
    _row(tmp_path, model="codex", family="openai", paths=["tools/check_thing.py"])
    _row(tmp_path, model="grok", family="xai", paths=["tools/check_thing.py"])
    v = g.check(tmp_path, [("tools/check_thing.py", 3, 1), ("README.md", 40, 2)],
                since=0)
    assert v.blocked is False
    assert "README.md" not in (v.message or "")


def test_a_sibling_repos_review_cannot_clear_a_code_push_here(tmp_path):
    """Runs 11 and 12 in the live ledger verified a peer repo's client deliverable.
    Under the old any-overlap rule such a row could license work here."""
    _row(tmp_path, paths=["output/example-client/deliverable.xlsx", "tools/a.py"])
    v = g.check(tmp_path, _multi(tmp_path, *[f"tools/{c}.py" for c in "abcdef"]),
                since=0)
    assert v.blocked is True


# F5 -- a run that did not complete verified nothing.

@pytest.mark.parametrize("row_kw,why", [
    ({"verified": False}, "explicitly marked unverified"),
    ({"rc": 1, "report_written": True}, "legacy row, non-zero exit"),
    ({"rc": 0, "report_written": False}, "legacy row, no report"),
])
def test_a_failed_run_does_not_clear_the_gate(tmp_path, row_kw, why):
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"], **row_kw)
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True, why
    assert "did not complete" in v.message


def test_a_successful_run_still_clears(tmp_path):
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"], verified=True)
    assert g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                   since=0).blocked is False


def test_a_waiver_is_not_treated_as_a_failed_run(tmp_path):
    """A waiver carries no rc and no report. It is a decision Nick typed, and the F5
    fix must not silently revoke it."""
    g.record_waiver(tmp_path, ["tools/career_scanner/scanner.py"], "deliberate")
    assert g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                   since=0).blocked is False


def test_legacy_rows_without_the_verified_field_still_clear(tmp_path):
    """The twelve rows written before 2026-09-06 carry rc and report_written. The fix
    must not invalidate them wholesale and block Nick's next push."""
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"], rc=0, report_written=True)
    assert g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                   since=0).blocked is False


# F7 -- unknown ledger state is not verified state.

def test_a_corrupt_line_BESIDE_a_good_row_blocks(tmp_path):
    """The pre-existing corrupt-ledger test used a ledger with NO valid rows, so it
    passed for the wrong reason: it blocked on emptiness, not on corruption. With one
    good row present, the old code shredded the bad line silently and cleared."""
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"])
    with g.ledger_path(tmp_path).open("a", encoding="utf-8") as fh:
        fh.write("{half a row\n")
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True
    assert "unreadable" in v.message


def test_a_valid_json_non_object_line_counts_as_corrupt(tmp_path):
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"])
    with g.ledger_path(tmp_path).open("a", encoding="utf-8") as fh:
        fh.write("[1, 2, 3]\n")
    assert g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                   since=0).blocked is True


def test_read_ledger_with_health_separates_rows_from_damage(tmp_path):
    _row(tmp_path, paths=["tools/a.py"])
    with g.ledger_path(tmp_path).open("a", encoding="utf-8") as fh:
        fh.write("{bad\n\n[1]\n")
    rows, corrupt = g.read_ledger_with_health(tmp_path)
    assert len(rows) == 1
    assert corrupt == 2


def test_read_ledger_still_returns_only_rows(tmp_path):
    """The wrapper's contract is unchanged for its other callers (summary,
    open_findings, waiver_count)."""
    _row(tmp_path, paths=["tools/a.py"])
    assert len(g.read_ledger(tmp_path)) == 1


# --- killing the 2026-09-06 mutation survivors ----------------------------------

def test_a_waiver_recorded_after_a_failed_run_still_clears(tmp_path):
    """The waiver branch must win on its own, not by accidentally falling through to
    the no-provenance default. A waiver row that also carries rc=1 is the case that
    separates the two, and without it the whole `if row.get("waived")` line can be
    deleted with the suite still green."""
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"],
         waived=True, rc=1, report_written=False)
    assert g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                   since=0).blocked is False


def test_the_block_message_names_only_the_conditions_that_actually_occurred(tmp_path):
    """A message that always lists stale, unusable and failed counts -- including
    zeros -- reads as diagnosis and is noise. Each clause must be conditional."""
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is True
    msg = v.message.lower()
    assert "older" not in msg
    assert "unreadable timestamp" not in msg
    assert "did not complete" not in msg


def test_a_stale_record_is_reported_without_the_other_two_clauses(tmp_path):
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00",
         paths=["tools/career_scanner/scanner.py"])
    since = time.mktime(time.strptime("2026-09-02", "%Y-%m-%d"))
    msg = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)],
                  since=since).message.lower()
    assert "older" in msg
    assert "unreadable timestamp" not in msg
    assert "did not complete" not in msg


def test_a_long_uncovered_list_is_truncated_with_a_count(tmp_path):
    names = [f"tools/f{i}.py" for i in range(8)]
    v = g.check(tmp_path, [(p, 20, 5) for p in names], since=0)
    assert v.blocked is True
    assert "(+2 more)" in v.message


def test_a_short_uncovered_list_carries_no_more_suffix(tmp_path):
    names = [f"tools/f{i}.py" for i in range(6)]
    v = g.check(tmp_path, [(p, 30, 5) for p in names], since=0)
    assert v.blocked is True
    assert "more)" not in v.message


# --- unlocated findings are surfaced, not silently equal ------------------------

def test_summary_marks_a_finding_with_no_location(tmp_path):
    _row(tmp_path, findings=[{"id": "F1", "severity": "P1", "summary": "vague",
                              "disposition": None}])
    out = g.summary(tmp_path)
    assert "(no location)" in out
    assert "1 with no location" in out


def test_summary_does_not_mark_a_located_finding(tmp_path):
    _row(tmp_path, findings=[{"id": "F1", "severity": "P1", "summary": "real",
                              "location": "tools/x.py:9", "disposition": None}])
    out = g.summary(tmp_path)
    assert "no location" not in out


def test_summary_counts_only_the_unlocated_ones(tmp_path):
    _row(tmp_path, findings=[
        {"id": "F1", "severity": "P0", "location": "a.py:1", "summary": "x",
         "disposition": None},
        {"id": "F2", "severity": "P1", "summary": "y", "disposition": None},
        {"id": "F3", "severity": "P2", "location": "  ", "summary": "z",
         "disposition": None}])
    assert "2 with no location" in g.summary(tmp_path)


# --- blast-radius tiers (2026-09-06) --------------------------------------------
# Nick chose the axis: "the latter is blast radius." Diff SIZE ranked a 400-line test
# refactor above a three-line Hard Rule edit. These tests pin the ordering that
# replaced it, and the bound that keeps the gate from becoming unpassable.

@pytest.mark.parametrize("path,tier", [
    ("CLAUDE.md", 3),
    ("memory/MEMORY.md", 3),
    (".claude/settings.json", 3),
    ("tools/check_public_pii.py", 3),
    ("tools/prepush_pii_guard.py", 3),
    ("output/example-client/090626-cover-letter.md", 3),
    (".claude/skills/apply/SKILL.md", 2),
    ("framework/style-guidelines.md", 2),
    ("tools/pipe_write.py", 2),
    ("output/analysis/090626-NEXT-HANDOFF.md", 2),
    ("tools/mutation_report.py", 1),
    ("tests/scripts/test_x.py", 1),
    ("README.md", 0),
    ("docs/usage.md", 0),
])
def test_blast_tier_of_a_path(path, tier):
    assert g.blast_tier([path])[0] == tier


def test_the_highest_tier_in_the_push_wins(the=None):
    """A push is as dangerous as its most dangerous file, never its average."""
    tier, triggers = g.blast_tier(["README.md", "tools/x.py", "CLAUDE.md"])
    assert tier == 3
    assert triggers == ["CLAUDE.md"]


def test_a_three_line_hard_rule_edit_outranks_a_large_test_refactor():
    """The whole point of the axis change, as one assertion."""
    rule = g.qualifies([("CLAUDE.md", 2, 1)])
    refactor = g.qualifies([("tests/scripts/test_x.py", 400, 380)])
    assert rule.tier > refactor.tier


def test_a_wired_hook_keeps_its_specific_reason_and_gets_tier_3():
    """The tier branch must not preempt the reason a reader acts on. Both matter:
    'changes a wired hook' says WHY, tier 3 says HOW MUCH."""
    v = g.qualifies([("tools/check_public_pii.py", 1, 1)])
    assert v.tier == 3
    assert "wired hook" in v.reason


# --- the WIRED_MODELS bound -----------------------------------------------------

def test_the_requirement_is_bounded_by_the_models_that_exist(monkeypatch):
    """Requiring two models while one is wired blocks every tier-2 push forever, and
    a gate that can only be waived is theatre. The tier still asks for two; the gate
    demands what is reachable."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex",))
    assert g.TIER_MODELS[2] == 2
    assert g.models_required(2) == 1


def test_wiring_a_second_model_activates_the_real_requirement(monkeypatch):
    """The activation step is one line. This asserts it is actually one line."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "gemini"))
    assert g.models_required(2) == 2
    assert g.models_required(3) == 2
    assert g.models_required(1) == 1
    assert g.models_required(0) == 0


def test_two_rows_from_the_SAME_model_are_one_verification(tmp_path, monkeypatch):
    """Independence is the product. A second pass by the same model reproduces the
    same blind spots, so it must not satisfy a two-model tier."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "gemini"))
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is True


def test_two_rows_from_DIFFERENT_models_clear_a_tier_3_path(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "gemini"))
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="gemini")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is False


def test_a_same_family_row_ALONE_does_not_cover_a_path(tmp_path, monkeypatch):
    """Fable was wired 2026-09-16 because it found what the cross-family models missed.
    The protection that came off (`no Anthropic verifier exists`) moved here: a verifier
    from the family that WROTE the code is additive, never sufficient, so one Fable row
    must not clear even a tier-1 path."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)  # the normal rule (2026-12-06 on)
    _row(tmp_path, paths=["tools/thing.py"], model="fable")
    v = g.check(tmp_path, [("tools/thing.py", 400, 10)], since=0)
    assert v.blocked is True, "a same-family verifier cleared a push on its own"


def test_a_same_family_row_CANNOT_fill_a_slot_a_tier_demands(tmp_path, monkeypatch):
    """CORRECTED 2026-09-16 by cross-model review (F2, P0). This test previously asserted
    the OPPOSITE and was wrong: it let a same-family verifier occupy the second of the two
    slots a tier-2 push demands, so {openai, anthropic} cleared a bar that used to require
    {openai, xai}. "Additive, never sufficient" is true at tier 1 and FALSE at tier 2 if
    the author's own family counts toward the requirement.

    So the tier's appetite must be met by OUTSIDE families alone. A same-family verifier
    earns its keep through the findings it produces, not by clearing a push."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: False)  # the normal rule
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is True


def test_two_OUTSIDE_families_still_clear_a_tier_3_path(tmp_path, monkeypatch):
    """The fix must not make the gate unsatisfiable: two genuinely independent families
    clear it, with or without a same-family row alongside."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="grok")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is False
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is False


def test_a_label_only_fable_row_resolves_to_the_author_family(tmp_path, monkeypatch):
    """The hole this closes: a row carrying `model: fable` and no `family` field would
    resolve to the literal "fable", read as a family OUTSIDE the author's, and clear a
    push on its own -- defeating the rule at the one place it matters. Live rows written
    by codex_verify carry `family`; a hand-written or third-party row may not."""
    assert g.row_model({"model": "fable"}) == "anthropic"
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)  # the normal rule (2026-12-06 on)
    _row(tmp_path, paths=["tools/thing.py"], model="fable")   # no family field
    assert g.check(tmp_path, [("tools/thing.py", 400, 10)], since=0).blocked is True


def test_every_wired_model_has_a_label_fallback_family(monkeypatch):
    """Any wired model missing from the map inherits the same hole. Asserted over the
    wired set so adding a fourth model cannot reintroduce it silently."""
    missing = [m for m in g.WIRED_MODELS if m not in g.LEGACY_MODEL_FAMILIES]
    assert not missing, f"no label->family fallback for {missing}"


def test_an_unstamped_row_is_attributed_to_the_only_model_there_was():
    """Every row before 2026-09-06 came from codex. Counting them as 'unknown' would
    let two legacy rows read as two independent models.

    Now expressed as a FAMILY: identities live in one namespace, so an unstamped row
    must resolve to openai rather than to the raw label "codex". Mixing the two
    namespaces let one provider clear a two-model tier (grok F1, 2026-09-07)."""
    assert g.row_model({}) == "openai"
    assert g.row_model({"model": "  "}) == "openai"
    assert g.row_model({"model": "codex"}) == "openai"
    # An unknown label has no known family; it stays itself rather than silently
    # joining someone else's bucket.
    assert g.row_model({"model": "gemini"}) == "gemini"


def test_the_legacy_family_map_agrees_with_the_model_table():
    """SINGLE SOURCE OF TRUTH, enforced rather than asserted in a comment. The mapping
    is duplicated here because importing codex_verify would be circular, and this repo
    has a rule that duplicated domain logic gets a parity test."""
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT))
    from tools import codex_verify as cvv
    for label, family in g.LEGACY_MODEL_FAMILIES.items():
        assert label in cvv.MODELS, f"{label} is not a wired model"
        assert cvv.MODELS[label].family == family, (
            f"{label}: gate says {family}, table says {cvv.MODELS[label].family}")


def test_the_block_message_says_the_second_model_is_missing(tmp_path, monkeypatch):
    """A shortfall the operator cannot see is a shortfall they cannot fix."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex",))
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is True
    assert "only 1 is wired" in v.message
    assert "WIRED_MODELS" in v.message


def test_a_governed_document_keeps_its_own_reason(the=None):
    """Since governed docs are now ALSO tier 2 via BLAST_RULES, the dedicated branch
    can be deleted with qualification unchanged -- only the reason degrades from
    'changes a governed document' to a generic tier line. The reason is what the
    operator reads to decide what to verify, so it is load-bearing."""
    v = g.qualifies([("output/analysis/090626-NEXT-HANDOFF.md", 4, 1)])
    assert v.qualified is True
    assert "governed document" in v.reason
    assert v.tier == 2


def test_no_shortfall_note_when_every_wanted_model_is_wired(tmp_path, monkeypatch):
    """The counterpart to test_the_block_message_says_the_second_model_is_missing.
    Without it the condition can be made unconditional and the gate reports a
    shortfall that does not exist, which trains the reader to ignore the line."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "gemini"))
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is True
    assert "is wired" not in v.message
    assert "WIRED_MODELS" not in v.message


# --- the hook must actually REACH the gate (2026-09-06) -------------------------

def test_the_hook_captures_stdin_before_the_pii_guard_consumes_it():
    """THE BUG THIS EXISTS FOR. githooks(5) delivers the pushed refs on stdin, and
    stdin can be read once. prepush_pii_guard.py calls sys.stdin.read(); the hook then
    ran its `while read` loop against an already-drained stdin, left $head empty, and
    took the `[ -z "$head" ] && exit 0` path. The cross-model gate NEVER RAN on a push
    to the public remote -- silently, exit 0, no output -- which is the only remote the
    PII branch fires on.

    Structural rather than behavioural because the behaviour depends on live ledger
    state, but it pins the exact ordering that broke: capture, THEN consume.
    """
    src = (REPO_ROOT / "tools" / "hooks" / "pre-push").read_text(encoding="utf-8")
    capture = src.index('refs="$(cat)"')
    # the INVOCATION, not the mention in the header comment
    guard = src.index('python3 "$checks/prepush_pii_guard.py"')
    loop = src.index("while read -r")
    assert capture < guard, "stdin must be captured BEFORE the PII guard reads it"
    assert capture < loop, "stdin must be captured BEFORE the ref loop"
    assert "<<REFS" in src, "the ref loop must read the captured copy, not raw stdin"


def test_the_installed_hook_matches_the_tracked_one():
    """.git/hooks/ is not version controlled. A fix landed in tools/hooks/ and never
    installed is a fix that does not run."""
    tracked = (REPO_ROOT / "tools" / "hooks" / "pre-push").read_bytes()
    installed = REPO_ROOT / ".git" / "hooks" / "pre-push"
    if not installed.is_file():
        pytest.skip("no installed hook in this checkout")
    assert installed.read_bytes() == tracked, (
        "run: bash tools/hooks/install.sh")


# REMOVED 2026-09-06: test_hook_and_gate_agree_on_the_current_HEAD_push.
# It was written to catch the stdin-drain defect and it DID NOT. Verified by
# reinstalling the defect deliberately (refs capture removed, heredoc removed,
# confirmed applied) and re-running: the test still passed. Two revisions were tried,
# the second requiring the gate's own "BLOCKED: cross-model verification" marker in
# stderr rather than a bare nonzero exit; neither failed against the broken hook and
# the reason was not established before the session ended.
#
# It is deleted rather than kept-and-weakened because a test named for a guarantee it
# does not enforce is worse than no test: the name reads as coverage. That is the same
# defect as the isinstance(v.blocked, bool) assertion replaced earlier today.
#
# The structural guard above IS proven -- it fails against the reinstalled defect --
# and it pins the exact ordering that broke. A real behavioural parity test needs a
# throwaway git repo with a controlled ledger so the verdict does not depend on live
# state; that is the right shape and it was not built tonight.


# --- parked is a DEBT, not a closed state (2026-09-07) --------------------------

def _f(fid, sev="P1", disp=None, why=None, summary="a finding"):
    d = {"id": fid, "severity": sev, "summary": summary, "disposition": disp}
    if why:
        d["why"] = why
    return d


def test_a_parked_finding_still_appears_in_the_summary(tmp_path):
    """THE BUG THIS EXISTS FOR. open_findings() filters on 'has any disposition', so
    parking a finding gave it the same silence as fixed and rejected. Nine were parked
    on 2026-09-07 -- including two live defects in the follow-up date logic that feeds
    the morning brief -- and /standup stopped showing every one of them."""
    _row(tmp_path, findings=[_f("F1", "P0", "parked", "real, deferred, needs a design call")])
    out = g.summary(tmp_path)
    assert "parked finding" in out
    assert "a finding" in out
    assert "needs a design call" in out


def test_a_parked_finding_is_NOT_counted_as_open(tmp_path):
    """The open count must keep meaning 'nobody has looked at these'. Folding parked
    in would overstate it and destroy the distinction the drain was built for."""
    _row(tmp_path, findings=[_f("F1", "P1", "parked", "deferred"), _f("F2")])
    assert len(g.open_findings(tmp_path)) == 1
    assert "1 open cross-model finding" in g.summary(tmp_path)


@pytest.mark.parametrize("disp", ["fixed", "rejected"])
def test_closed_states_do_NOT_appear_in_the_parked_section(tmp_path, disp):
    """fixed and rejected are done. Surfacing them would make the section noise, and a
    noisy section is one the reader learns to skip."""
    _row(tmp_path, findings=[_f("F1", "P1", disp, "closed out")])
    assert g.parked_findings(tmp_path) == []
    assert "parked finding" not in g.summary(tmp_path)


def test_a_ledger_with_ONLY_parked_findings_still_renders(tmp_path):
    """The early return fires when there is nothing to say. A parked debt is something
    to say, so it must not short-circuit to silence."""
    _row(tmp_path, findings=[_f("F1", "P1", "parked", "deferred")])
    assert g.summary(tmp_path) != ""


def test_a_parked_finding_with_no_reason_still_shows(tmp_path):
    """--why is required by the writer, but a hand-edited row may lack it. Dropping the
    finding because its reason is missing would hide the debt to protect the format."""
    _row(tmp_path, findings=[_f("F1", "P1", "parked", None, summary="no reason given")])
    assert "no reason given" in g.summary(tmp_path)


def test_parked_findings_are_ordered_most_severe_first(tmp_path):
    _row(tmp_path, findings=[_f("F1", "P2", "parked", "c", summary="low"),
                             _f("F2", "P0", "parked", "a", summary="high"),
                             _f("F3", "P1", "parked", "b", summary="mid")])
    out = g.summary(tmp_path)
    assert out.index("high") < out.index("mid") < out.index("low")


def test_no_parked_section_when_there_is_nothing_parked(tmp_path):
    """test_closed_states_do_NOT_appear_in_the_parked_section passes for the WRONG
    REASON: with no open findings and no waivers, summary() early-returns "" and the
    parked branch is never reached, so the assertion holds trivially. This forces the
    branch to be evaluated by giving it an open finding to render first."""
    _row(tmp_path, findings=[_f("F1", "P1", None), _f("F2", "P2", "fixed", "done")])
    out = g.summary(tmp_path)
    assert out != ""
    assert "open cross-model finding" in out
    assert "parked finding" not in out


def test_a_parked_finding_without_a_reason_prints_no_why_line(tmp_path):
    """An empty `why:` label is worse than none: it reads as a reason that was given
    and lost, rather than one that was never recorded."""
    _row(tmp_path, findings=[_f("F1", "P1", "parked", None, summary="bare")])
    out = g.summary(tmp_path)
    assert "bare" in out
    assert "why:" not in out


def test_a_long_reason_is_truncated_with_an_ellipsis(tmp_path):
    _row(tmp_path, findings=[_f("F1", "P1", "parked", "x" * 400, summary="s")])
    out = g.summary(tmp_path)
    assert "..." in out
    assert "x" * 200 not in out


def test_a_short_reason_is_printed_whole_without_an_ellipsis(tmp_path):
    """The counterpart. Without it the comparison can be inverted and every reason
    grows an ellipsis it did not earn."""
    _row(tmp_path, findings=[_f("F1", "P1", "parked", "short and complete", summary="s")])
    out = g.summary(tmp_path)
    assert "why: short and complete" in out
    assert "..." not in out


# --- the durability half of e998825 (2026-09-06) --------------------------------
# append_row takes an advisory lock and then flushes and fsyncs. The lock is covered
# by test_inbox_lock.py; the flush and the fsync were not covered by anything, and
# both survived mutation -- the two lines that ARE the durability guarantee of a fix
# whose commit subject is "the ledger writer erased audit rows it reported success
# for" could be deleted with the whole suite green.
#
# Durability across a power loss is not observable in-process, and the enclosing
# `with` closes the handle anyway, so neither line changes anything a normal test can
# see. The one observable handle is ORDERING: at the instant fsync runs, the row must
# already have left Python's userspace buffer, or fsync is syncing nothing.

def test_append_row_fsyncs_and_does_it_AFTER_flushing(tmp_path, monkeypatch):
    """Kills both survivors at once.

    Drop os.fsync and the spy never fires. Drop fh.flush() and the spy fires while the
    row is still buffered in userspace, so an independent read of the file at that
    instant sees nothing -- which is precisely what fsync-without-flush means: a
    durability call that persists an empty buffer.
    """
    import os as _os
    seen: list[str] = []
    real_fsync = _os.fsync

    def spy(fd):
        try:
            seen.append(g.ledger_path(tmp_path).read_text(encoding="utf-8"))
        except OSError:
            seen.append("")
        return real_fsync(fd)

    monkeypatch.setattr(_os, "fsync", spy)
    g.append_row(tmp_path, {"recorded": "2026-09-06T23:00:00+00:00",
                            "target": "durability-probe", "paths": ["tools/x.py"],
                            "findings": [], "waived": False})

    assert seen, "os.fsync was never called: the durability guarantee is absent"
    assert any("durability-probe" in s for s in seen), (
        "fsync ran before the row left Python's buffer -- fh.flush() is missing, so "
        "fsync is syncing an empty file and persists nothing")


def test_the_row_is_on_disk_and_readable_after_append_row_returns(tmp_path):
    """The weaker guarantee that must also hold, and that no test asserted either."""
    g.append_row(tmp_path, {"recorded": "2026-09-06T23:00:00+00:00",
                            "target": "visible", "paths": [], "findings": []})
    rows, corrupt = g.read_ledger_with_health(tmp_path)
    assert corrupt == 0
    assert [r["target"] for r in rows] == ["visible"]


# --- the gate must not exempt itself ------------------------------------------
#
# Found 2026-09-07 by cross-model review (F1, P0) after Nick said a change here "has a
# high blast radius" and the code disagreed. It did: tiering keyed on FILENAME PREFIX,
# so tools/prepush_pii_guard.py was tier 3 and tools/cross_model_gate.py -- the file
# that DECIDES what needs review -- was tier 1. Protection depended on what a file
# happened to be called.

ENFORCEMENT_PATHS = [
    "tools/cross_model_gate.py",
    "tools/codex_verify.py",
    "tools/hooks/pre-push",
    "tools/hooks/install.sh",
]


@pytest.mark.parametrize("path", ENFORCEMENT_PATHS)
def test_the_enforcement_machinery_is_tier_3(path):
    """The gate, the wrapper that feeds it, and the hook that runs it. A wrong call in
    any of these silently governs every future push, which is the tier-3 definition."""
    assert g.blast_tier([path])[0] == 3


def test_a_small_change_to_the_gate_qualifies():
    """The exact shape that returned qualified=False before this fix: an ordinary
    maintenance edit to the gate plus its test, both under every size threshold."""
    v = g.qualifies([("tools/cross_model_gate.py", 60, 0),
                     ("tests/scripts/test_cross_model_gate.py", 40, 0)])
    assert v.qualified is True
    assert v.tier == 3


@pytest.mark.parametrize("path", ENFORCEMENT_PATHS + [
    "tools/check_public_pii.py", "tools/prepush_pii_guard.py",
])
def test_blast_classification_and_the_qualifying_branch_agree(path):
    """SINGLE SOURCE OF TRUTH. Before this fix two patterns described 'is this
    enforcement machinery' and disagreed: HOOK_RE was unanchored
    `tools/(check_|prepush_|.*_guard)` while the tier-3 rule was
    `^tools/(check_|prepush_)|_guard\\.py$`. Two definitions of one concept drift, and
    then the concept has two meanings. Both consumers must now read one predicate."""
    assert g.is_enforcement_asset(path) is True
    assert g.blast_tier([path])[0] == 3
    assert g.qualifies([(path, 1, 1)]).qualified is True


@pytest.mark.parametrize("path", [
    "tools/todo_write.py", "docs/usage.md", "tests/scripts/test_inbox_census.py",
])
def test_ordinary_files_are_not_enforcement_assets(path):
    """The predicate must not widen into 'everything under tools/'. A gate that fires
    on every push makes the waiver a reflex keystroke, which is the theatre Nick named
    as the thing to avoid."""
    assert g.is_enforcement_asset(path) is False


# --- one table: tier and reason come from the same rule ------------------------
#
# Consolidation, 2026-09-07. Before this, the tier came from BLAST_RULES and the reason
# came from a separate ladder of `if` branches in qualifies() that re-tested the same
# paths. Two mechanisms over one concept, which is the HOOK_RE defect one level up.
#
# It was not merely untidy. The `docs` branch fired BEFORE the tier check and set
# `triggers` to the governed docs, so a push carrying CLAUDE.md AND a handoff reported
# tier 3 while requiring coverage of the handoff only. The Hard Rule file was exempt.

def test_every_rule_carries_a_reason():
    """SINGLE SOURCE OF TRUTH. A rule that sets a tier without saying why forces the
    explanation back into a branch somewhere else, which is how the two drifted."""
    for rule in g.BLAST_RULES:
        assert rule.reason.strip(), f"tier-{rule.tier} rule has no reason"


def test_classify_returns_tier_triggers_and_reason_from_the_same_rule():
    tier, triggers, reason = g.classify(["tools/cross_model_gate.py"])
    assert tier == 3
    assert triggers == ["tools/cross_model_gate.py"]
    assert "enforcement machinery" in reason


def test_a_tier_1_path_also_gets_a_reason():
    """The old branch ladder had no tier-1 arm, so a tier-1 path had a tier and no
    explanation. In the table shape every rule carries both by construction."""
    tier, _triggers, reason = g.classify(["tools/inbox_census.py"])
    assert tier == 1
    assert reason.strip()


def test_the_highest_tier_rule_sets_the_triggers_not_the_first_branch():
    """THE BUG THIS FIXES. CLAUDE.md is tier 3 and a handoff is tier 2. Coverage must
    be required for the tier-3 path; before consolidation it was required for the
    handoff instead, leaving the Hard Rule file unverified on the same push."""
    v = g.qualifies([("CLAUDE.md", 3, 1),
                     ("output/analysis/090726-handoff.md", 10, 0)])
    assert v.tier == 3
    assert "CLAUDE.md" in v.triggers
    assert "output/analysis/090726-handoff.md" not in v.triggers


def test_the_verdict_reason_is_the_classified_reason(): 
    """No second mechanism. What qualifies the push and what explains it are the same
    lookup, so they cannot disagree about why."""
    paths = ["tools/check_public_pii.py"]
    _tier, _triggers, reason = g.classify(paths)
    v = g.qualifies([(paths[0], 1, 1)])
    assert v.reason.startswith(reason)


def test_classification_does_not_depend_on_rule_order(monkeypatch):
    """classify() takes the HIGHEST matching tier, not the first rule that hits.

    Added because a hand-mutant that swapped highest-tier for first-match survived the
    whole suite: BLAST_RULES is written highest-tier-first, so the two implementations
    agree on every naturally-ordered case and no test could tell them apart. The code
    comment asserted the ordering was non-load-bearing and nothing checked it.

    Reversing the table puts the tier-1 rule first. First-match then returns tier 1 for
    a push containing CLAUDE.md, which would demand ONE model for a Hard Rule edit.
    """
    monkeypatch.setattr(g, "BLAST_RULES", list(reversed(g.BLAST_RULES)))
    tier, triggers, _reason = g.classify(["tools/inbox_census.py", "CLAUDE.md"])
    assert tier == 3
    assert triggers == ["CLAUDE.md"]


# --- every path at the winning tier must be covered, not just the first ---------
#
# Codex F1 (P0) on commit 1e36d9c, 2026-09-07. The consolidation used a strict
# `rule.tier > best.tier`, so only the FIRST rule reaching the maximum tier supplied
# triggers. `check()` turns triggers into the required coverage set, so peer paths at
# the same tier rode through unverified.
#
# This is the SAME defect the consolidation was written to fix, moved one step: the
# commit message claimed CLAUDE.md was no longer exempt, and it was exempt again as
# soon as it was pushed alongside the gate, because both are tier 3 under different
# rules. Winner-take-all is the wrong operation for a coverage set.

def test_two_rules_at_the_same_tier_both_contribute_triggers():
    """framework/ and a governed doc are both tier 2, under different rules. A
    verification covering one must not license the other."""
    v = g.qualifies([("framework/rules.md", 1, 0),
                     ("output/analysis/x-handoff.md", 1, 0)])
    assert v.tier == 2
    assert set(v.triggers) == {"framework/rules.md", "output/analysis/x-handoff.md"}


def test_the_gate_and_CLAUDE_md_are_both_required_when_pushed_together():
    """Both tier 3, different rules. This is the exact case the previous commit
    claimed to fix and did not."""
    v = g.qualifies([("tools/cross_model_gate.py", 1, 1), ("CLAUDE.md", 3, 1)])
    assert v.tier == 3
    assert set(v.triggers) == {"tools/cross_model_gate.py", "CLAUDE.md"}


def test_lower_tier_paths_stay_out_of_the_required_set():
    """The union is over the WINNING tier only. Widening it to every matched path
    would demand coverage of every file in the push, which is how a gate becomes a
    reflex waiver."""
    v = g.qualifies([("CLAUDE.md", 3, 1),
                     ("output/analysis/x-handoff.md", 1, 0),
                     ("tools/inbox_census.py", 2, 0)])
    assert v.tier == 3
    assert set(v.triggers) == {"CLAUDE.md"}


def test_same_tier_aggregation_does_not_depend_on_rule_order(monkeypatch):
    """The earlier order test used a tier-1/tier-3 pair, so it only proved the numeric
    maximum was picked. It could not see the same-tier loss."""
    paths = ["framework/rules.md", "output/analysis/x-handoff.md"]
    forward = g.classify(paths)
    monkeypatch.setattr(g, "BLAST_RULES", list(reversed(g.BLAST_RULES)))
    reversed_result = g.classify(paths)
    assert forward[0] == reversed_result[0]
    assert set(forward[1]) == set(reversed_result[1])


def test_the_reason_names_only_rules_that_actually_matched():
    """Two mutation survivors lived here. Both tier-3 rules are scanned when the tier
    is 3, but only the one with hits may contribute wording -- otherwise a push that
    touches the gate alone reports that it also changes a governing document, which is
    a false statement in the block message a human is about to act on."""
    _tier, _triggers, reason = g.classify(["tools/cross_model_gate.py"])
    assert "enforcement machinery" in reason
    assert "governing document" not in reason
    assert ";" not in reason, f"a rule with no hits contributed wording: {reason!r}"


# --- independence is counted by FAMILY, not by label --------------------------
#
# Cross-model review F2 (P0), 2026-09-07: the gate counted distinct `model` strings, so
# two rows labelled "codex" and "gpt5" would have satisfied a tier-3 two-model
# requirement while both came from OpenAI. Counting labels measures spelling, not
# independence.

def test_two_rows_from_the_same_family_count_as_one_perspective(tmp_path):
    _row(tmp_path, model="codex", family="openai", paths=["CLAUDE.md"])
    _row(tmp_path, model="gpt5", family="openai", paths=["CLAUDE.md"])
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is True, "two OpenAI rows are one perspective, not two"


def test_two_rows_from_different_families_satisfy_a_tier_3_path(tmp_path):
    _row(tmp_path, model="codex", family="openai", paths=["CLAUDE.md"])
    _row(tmp_path, model="grok", family="xai", paths=["CLAUDE.md"])
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is False


def test_a_legacy_row_without_family_falls_back_to_its_model_name(tmp_path):
    """31 rows predate the field. They must keep counting as the one perspective they
    were, not become uncountable."""
    _row(tmp_path, model="codex", paths=["tools/career_scanner/scanner.py"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is False


def test_tier_3_now_demands_two_models():
    """The whole point of wiring the second one."""
    assert len(g.WIRED_MODELS) >= 2
    assert g.models_required(3) == 2
    assert g.models_required(2) == 2


# --- diagnostics must count only RELEVANT rows ---------------------------------
#
# 2026-09-07. The block message said "32 matching record(s) are OLDER than the work".
# 25 of those 32 were about entirely unrelated files: the counter incremented for every
# old row in the ledger. "matching" was false, the number sounded like evidence, and it
# caused a P0 escalation against the wrong defect. A diagnostic that misleads is worse
# than no diagnostic, because it gets believed.

def test_stale_counts_only_rows_touching_a_required_path(tmp_path):
    later = time.time() + 60
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00",
         paths=["tools/career_scanner/scanner.py"])          # relevant, stale
    for i in range(5):
        _row(tmp_path, recorded="2026-09-01T10:00:00+00:00",
             paths=[f"output/analysis/unrelated-{i}.md"])     # irrelevant, stale
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=later)
    assert v.blocked is True
    assert "1 matching record" in v.message, v.message
    assert "6 matching" not in v.message


def test_unreadable_timestamps_count_only_when_relevant(tmp_path):
    _row(tmp_path, recorded="not-a-date", paths=["tools/career_scanner/scanner.py"])
    for i in range(4):
        _row(tmp_path, recorded="not-a-date", paths=[f"docs/other-{i}.md"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert "1 record(s) have an unreadable timestamp" in v.message, v.message


def test_failed_runs_count_only_when_relevant(tmp_path):
    _row(tmp_path, verified=False, paths=["tools/career_scanner/scanner.py"])
    for i in range(3):
        _row(tmp_path, verified=False, paths=[f"framework/x-{i}.md"])
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert "1 record(s) came from a run that did not complete" in v.message, v.message


def test_a_legacy_label_and_its_family_are_ONE_perspective(tmp_path):
    """Grok F1 (P0), 2026-09-07, against the family fix committed hours earlier.

    row_model returned the `family` when present and the raw `model` label otherwise,
    so a legacy row {model: codex} yielded "codex" while a new row {family: openai}
    yielded "openai". Two different strings, one provider, and the set-of-identities
    count read them as two independent perspectives -- clearing a tier-3 push with a
    single vendor. The fix for label-counting reintroduced label-counting through a
    namespace collision.
    """
    _row(tmp_path, model="codex", paths=["CLAUDE.md"])                    # legacy
    _row(tmp_path, model="codex", family="openai", paths=["CLAUDE.md"])   # current
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is True, "one provider must not satisfy a two-model tier"


def test_known_legacy_labels_resolve_to_their_family():
    assert g.row_model({"model": "codex"}) == g.row_model({"family": "openai"})
    assert g.row_model({"model": "grok"}) == g.row_model({"family": "xai"})


# --- B2 (closeout 2026-09-23): the gate reads open findings -------------------------
#
# check() counted only freshness and model families, so a fresh run from a second
# family cleared a push while that same ledger held open P0s against the pushed code.
# "Fix before the push clears" was enforced by nothing.

SCANNER = "tools/career_scanner/scanner.py"


def _p0(fid="F1", disposition=None, severity="P0"):
    return {"id": fid, "severity": severity, "summary": "a real defect",
            "location": f"{SCANNER}:10", "disposition": disposition}


def test_an_open_P0_on_a_pushed_path_blocks_an_otherwise_covered_push(tmp_path):
    _row(tmp_path, findings=[_p0()])
    v = g.check(tmp_path, [(SCANNER, 200, 40)], since=0)
    assert v.blocked is True
    assert "1.F1" in v.message                      # the finding_write address
    assert "finding_write" in v.message


def test_the_open_P0_names_every_blocking_address(tmp_path):
    _row(tmp_path, findings=[_p0("F1"), _p0("F2")])
    _row(tmp_path, findings=[_p0("F7")])
    v = g.check(tmp_path, [(SCANNER, 200, 40)], since=0)
    assert v.blocked is True
    for addr in ("1.F1", "1.F2", "2.F7"):
        assert addr in v.message


@pytest.mark.parametrize("disp", ["fixed", "rejected"])
def test_a_closed_P0_does_not_block(tmp_path, disp):
    _row(tmp_path, findings=[_p0(disposition=disp)])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is False


# --- a parked P0 blocks until Nick accepts it (2026-10-14) ---------------------------
#
# `parked` cleared a P0 exactly as `fixed` did, because the check asked for findings
# with no disposition at all. The agent could park and push in one motion; 102 P0s were
# parked by the day this changed. Codex 335.F1.

def test_a_parked_P0_still_blocks(tmp_path):
    _row(tmp_path, findings=[_p0(disposition="parked")])
    v = g.check(tmp_path, [(SCANNER, 200, 40)], since=0)
    assert v.blocked is True
    assert "1.F1" in v.message and "accept" in v.message


def test_an_accepted_parked_P0_does_not_block(tmp_path):
    f = _p0(disposition="parked")
    f["accepted_by"] = "owner"
    _row(tmp_path, findings=[f])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is False


def test_a_legacy_accepted_P0_does_not_block(tmp_path):
    import finding_write as fw
    f = _p0(disposition="parked")
    f["accepted_by"] = fw.LEGACY_ACCEPTOR
    _row(tmp_path, findings=[f])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is False


def test_acceptance_on_a_non_parked_finding_does_not_unblock_it(tmp_path):
    """accepted_by is meaningful only on a parked finding. An open P0 carrying a stray
    acceptance field (a hand edit, or one left behind) is still unanswered."""
    f = _p0(disposition=None)
    f["accepted_by"] = "owner"
    _row(tmp_path, findings=[f])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is True


def test_the_block_names_which_P0s_await_acceptance(tmp_path):
    _row(tmp_path, findings=[_p0("F1"), _p0("F2", disposition="parked")])
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=0).message
    tail = msg.split("awaiting acceptance:")[1].splitlines()[0]
    assert "1.F2" in tail and "1.F1" not in tail


def test_a_parked_P0_blocks_even_a_small_push(tmp_path):
    _row(tmp_path, paths=["tools/friction_log.py"], findings=[_p0(disposition="parked")])
    v = g.check(tmp_path, [("tools/friction_log.py", 4, 1)], since=0)
    assert v.qualified is False and v.blocked is True


def test_a_P0_awaiting_acceptance_is_listed_by_name_in_the_summary(tmp_path):
    _row(tmp_path, findings=[_f("F1", "P0", "parked", "design call", summary="waiting one")])
    out = g.summary(tmp_path)
    head, _, rest = out.partition("BLOCKING pushes")
    assert "1 parked P0(s)" in head
    assert "waiting one" in rest.split("parked finding(s)")[0]


def test_legacy_acceptances_are_counted_not_listed(tmp_path):
    import finding_write as fw
    f = _f("F1", "P0", "parked", "old", summary="legacy one")
    f["accepted_by"] = fw.LEGACY_ACCEPTOR
    _row(tmp_path, findings=[f, _f("F2", "P1", "parked", "x", summary="normal one")])
    out = g.summary(tmp_path)
    assert "legacy one" not in out
    assert "1 P0s accepted as legacy" in out
    assert "normal one" in out
    assert "BLOCKING" not in out


def test_an_owner_accepted_P0_is_still_listed_as_parked_debt(tmp_path):
    f = _f("F1", "P0", "parked", "ship it", summary="accepted one")
    f["accepted_by"] = "owner"
    _row(tmp_path, findings=[f])
    out = g.summary(tmp_path)
    assert "accepted one" in out and "BLOCKING" not in out


@pytest.mark.parametrize("sev", ["P1", "P2"])
def test_an_open_P1_or_P2_does_not_block(tmp_path, sev):
    """Only P0 blocks; P1s are carried, per the pre-lock disposition rule."""
    _row(tmp_path, findings=[_p0(severity=sev)])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is False


def test_an_open_P0_on_an_unrelated_path_does_not_block(tmp_path):
    _row(tmp_path)                                               # covers the push
    _row(tmp_path, paths=["tools/todo_write.py"], findings=[_p0()])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is False


def test_an_OLD_open_P0_still_blocks(tmp_path):
    """Age is not a disposition. A stale row cannot COVER the push, but its open P0 is
    still an unanswered finding against the code being pushed."""
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00", findings=[_p0()])
    _row(tmp_path, recorded="2026-09-10T10:00:00+00:00")        # fresh, clean cover
    since = time.mktime(time.strptime("2026-09-05", "%Y-%m-%d"))
    v = g.check(tmp_path, [(SCANNER, 200, 40)], since=since)
    assert v.blocked is True and "1.F1" in v.message


def test_an_open_P0_from_a_failed_run_still_blocks(tmp_path):
    """A run that did not complete cannot clear a push; findings it did record are
    still findings."""
    _row(tmp_path)
    _row(tmp_path, verified=False, findings=[_p0()])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is True


def test_a_blank_disposition_is_open(tmp_path):
    _row(tmp_path, findings=[_p0(disposition="   ")])
    assert g.check(tmp_path, [(SCANNER, 200, 40)], since=0).blocked is True


def test_the_P0_block_does_not_claim_the_path_is_uncovered(tmp_path):
    _row(tmp_path, findings=[_p0()])
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=0).message
    assert "Uncovered" not in msg


def test_uncovered_and_open_P0_are_both_reported(tmp_path):
    _row(tmp_path, recorded="2026-09-01T10:00:00+00:00", findings=[_p0()])
    since = time.mktime(time.strptime("2026-09-05", "%Y-%m-%d"))
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=since).message
    assert "Uncovered" in msg and "1.F1" in msg


def test_a_small_push_to_a_path_with_an_open_P0_is_blocked(tmp_path):
    """Cross-model 2026-09-23 (Codex round 2, F1, P0). The P0 check ran only after
    qualification, so a push too small to need verification went straight past an open
    P0 on the very file it changed."""
    _row(tmp_path, paths=["tools/friction_log.py"], findings=[_p0()])
    v = g.check(tmp_path, [("tools/friction_log.py", 4, 1)], since=0)
    assert v.qualified is False
    assert v.blocked is True and "1.F1" in v.message


def test_a_small_push_with_no_open_P0_still_needs_nothing(tmp_path):
    _row(tmp_path, paths=["tools/friction_log.py"], findings=[_p0(disposition="fixed")])
    v = g.check(tmp_path, [("tools/friction_log.py", 4, 1)], since=0)
    assert v.blocked is False and "no cross-model verification required" in v.message


def test_the_address_matches_finding_write(tmp_path):
    """One addressing scheme. The gate prints the address finding_write.set accepts."""
    import finding_write as fw
    _row(tmp_path, findings=[])
    _row(tmp_path, findings=[_p0("F3")])
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=0).message
    addrs = [f["addr"] for f in fw.collect(tmp_path, only_open=True, severity="P0")]
    assert addrs == ["2.F3"] and "2.F3" in msg


def test_a_long_P0_list_is_truncated_with_a_count(tmp_path):
    _row(tmp_path, findings=[_p0(f"F{i}") for i in range(1, 15)])
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=0).message
    assert "14 unresolved P0" in msg and "(+2 more)" in msg and "1.F13" not in msg


def test_twelve_P0s_carry_no_more_suffix(tmp_path):
    _row(tmp_path, findings=[_p0(f"F{i}") for i in range(1, 13)])
    msg = g.check(tmp_path, [(SCANNER, 200, 40)], since=0).message
    assert "more)" not in msg.split("unresolved P0")[1].split("List:")[0]


def test_an_open_P0_on_a_changed_NON_TRIGGER_path_still_blocks(tmp_path):
    """Cross-model 2026-09-23 F1 (P0). The P0 check read the TRIGGER set, which a
    higher-tier path narrows to itself, so an open P0 on a lower-tier changed file in the
    same push was ignored. The check reads every changed path."""
    hook = "tools/check_draft_voice.py"                    # tier-3 trigger
    low = "tools/friction_log.py"                           # changed, not a trigger
    _row(tmp_path, paths=[hook])                            # covers the trigger
    _row(tmp_path, paths=[low], findings=[_p0("F9")])
    v = g.check(tmp_path, [(hook, 3, 1), (low, 4, 1)], since=0)
    assert v.qualified and low not in (v.triggers or [])
    assert v.blocked is True and "2.F9" in v.message


def test_cli_RECORDS_a_waiver_that_bypasses_an_open_P0_on_a_small_push(tmp_path):
    """Cross-model 2026-09-23 final round (Codex F1 / Grok F4, P0). Once open P0s block
    every push, waiving a small push past one is a real skip; it exited 0 and recorded
    nothing because the recording was gated on qualification."""
    _row(tmp_path, paths=["docs/usage.md"], findings=[_p0()])
    r = _cli(tmp_path, "3\t0\tdocs/usage.md\n", {"CODEX_VERIFY_WAIVE": "ship the typo fix"})
    assert r.returncode == 0 and "WAIVED" in r.stderr
    assert [x for x in g.read_ledger(tmp_path) if x.get("waived")][0]["reason"] == \
        "ship the typo fix"



# --- Grok-outage exception (Nick, 2026-10-30; again 2026-11-26): Fable stands in for one slot ---

def test_the_fable_sole_window_ends_2026_12_05():
    """Nick 2026-11-29 (L1 c): the sole window ends 2026-12-05 and was not reopened 12-08."""
    from datetime import date
    days = [date(2026, 11, d) for d in (28, 29, 30)] + [date(2026, 12, d) for d in range(1, 6)]
    for day in days:             # every day of the window, so `==` cannot pass (Grok r1 F3)
        assert g.fable_sole_active(day) is True
    assert g.fable_sole_active(date(2026, 12, 6)) is False


def test_the_fable_standin_window_ends_2027_01_01():
    """Nick 2026-12-28 (codex-verify.md RULING Q438 a): Fable fills the Grok slot to 2027-01-01."""
    from datetime import date
    for day in ([date(2026, 11, 28)] + [date(2026, 12, d) for d in range(1, 32)]
                + [date(2027, 1, 1)]):
        assert g.fable_standin_active(day) is True
    # the end is a full date: the next day is outside, and so are the same days a year later
    for day in (date(2027, 1, 2), date(2027, 12, 28), date(2028, 1, 1)):
        assert g.fable_standin_active(day) is False
    assert g.FABLE_STANDIN_UNTIL == date(2027, 1, 1)


def test_during_the_sole_window_fable_alone_clears_and_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0, tip=None, record=True)
    assert v.blocked is False and "Fable as sole reviewer" in v.message
    rows = [json.loads(x) for x in (tmp_path / g.SOLE_LEDGER).read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["paths"] == ["CLAUDE.md"] and rows[0]["kind"] == "check"
    assert rows[0]["until"] == "2026-12-05"


def test_after_the_sole_window_fable_alone_blocks_and_records_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is True
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_two_outside_families_never_count_as_sole(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="grok")
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is False and "sole reviewer" not in v.message
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_a_sole_clearing_preview_records_nothing(tmp_path, monkeypatch):
    """standin-1205 F2: suite_record's pre-check calls the gate too; only the push records."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is False and "Fable as sole reviewer" in v.message
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_main_records_a_sole_clearing_push(tmp_path, monkeypatch):
    """The pre-push hook's entry point is the one caller that records (F2)."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    monkeypatch.delenv("CODEX_VERIFY_WAIVE", raising=False)
    monkeypatch.delenv(g.PREVIEW_ENV, raising=False)
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    numstat = tmp_path / "numstat.txt"
    numstat.write_text("3\t1\tCLAUDE.md\n")
    assert g.main(["--repo-root", str(tmp_path), "--numstat", str(numstat),
                   "--since", "0"]) == 0
    rows = (tmp_path / g.SOLE_LEDGER).read_text().splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["kind"] == "check"


def test_a_preview_run_of_the_hook_records_nothing(tmp_path, monkeypatch):
    """standin-1205 r2 F1: land_branch.preview_gate runs the real hook for a push that has
    not happened; PREVIEW_ENV suppresses the record and leaves the verdict alone."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    monkeypatch.delenv("CODEX_VERIFY_WAIVE", raising=False)
    monkeypatch.setenv(g.PREVIEW_ENV, "1")
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    numstat = tmp_path / "numstat.txt"
    numstat.write_text("3\t1\tCLAUDE.md\n")
    assert g.main(["--repo-root", str(tmp_path), "--numstat", str(numstat),
                   "--since", "0"]) == 0
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_the_sole_record_lands_in_the_main_checkout_from_a_worktree(tmp_path):
    """standin-1205 F1: land_branch pushes from a throwaway worktree that is deleted after
    the push, so a record written there is lost. It goes to the main checkout."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (main / "tools").mkdir()
    wt = tmp_path / "wt"
    (wt / "tools").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    g.record_sole(wt, "abc", ["x"], "chain")
    assert not (wt / g.SOLE_LEDGER).exists()
    rows = (main / g.SOLE_LEDGER).read_text().splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["tip"] == "abc"


def test_during_the_sole_window_no_fable_row_blocks(tmp_path, monkeypatch):
    """standin-1205 F4: the sole window needs the author family's row; none, or only an
    outside family short of the tier's need, still blocks."""
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0, record=True).blocked is True
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0, record=True).blocked is True
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_the_sole_record_never_raises(tmp_path):
    g.record_sole(tmp_path / "no-such-dir", "abc", ["x"], "check")   # OSError swallowed


def test_during_the_exception_codex_plus_fable_clears_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is False and "Fable standing in for Grok" in v.message


def test_during_the_exception_fable_alone_never_clears(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    _row(tmp_path, paths=["CLAUDE.md"], model="fable")
    assert g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0).blocked is True


def test_codex_plus_grok_does_not_mention_the_exception(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    _row(tmp_path, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, paths=["CLAUDE.md"], model="grok")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0)
    assert v.blocked is False and "Fable" not in v.message


def test_a_mirrored_row_with_worktree_fields_still_clears_the_gate(tmp_path):
    """findings-durable-1116 (Part B amendment 2): main's mirror rows carry "worktree" and
    "worktree_run". The gate must read such a row exactly as it reads any other."""
    _row(tmp_path, paths=["tools/career_scanner/scanner.py"],
         worktree="/x/claude-worktrees/some-branch", worktree_run=7, model="codex")
    v = g.check(tmp_path, [("tools/career_scanner/scanner.py", 200, 40)], since=0)
    assert v.blocked is False


# --- TREE KEY (Nick, 2026-11-16: "Tree hash") ----------------------------------
# A review covers a push when it reviewed the same final tree as the pushed tip. Under
# the committer-time rule any new commit voided every review, even a message amend with
# an identical tree. A tree-keyed row ignores time; a row WITHOUT `tree` is legacy and
# keeps the time rule unchanged (every test above runs with no tip and no tree).

def _tree_repo(tmp_path):
    """A real git repo at tmp_path, so `<tip>^{tree}` resolves the way the hook's does."""
    import subprocess

    def git(*a):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
            cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q")
    scanner = tmp_path / "tools" / "career_scanner" / "scanner.py"
    scanner.parent.mkdir(parents=True)
    scanner.write_text("x = 1\n")
    git("add", "tools/career_scanner/scanner.py")
    git("commit", "-qm", "work")
    return git


_PUSH = [("tools/career_scanner/scanner.py", 200, 40)]
_FAR_FUTURE = 4102444800.0  # 2100-01-01: newer than every row, so time alone clears nothing


def test_a_same_tree_recommit_after_the_review_still_clears(tmp_path):
    git = _tree_repo(tmp_path)
    reviewed = git("rev-parse", "HEAD^{tree}")
    _row(tmp_path, tree=reviewed)
    git("commit", "-q", "--amend", "-m", "same tree, new message")
    v = g.check(tmp_path, _PUSH, since=_FAR_FUTURE, tip=git("rev-parse", "HEAD"))
    assert v.blocked is False, v.message


def test_a_content_change_after_the_review_blocks_even_with_a_newer_row(tmp_path):
    """Fails closed: a different tree covers nothing, however recent the row."""
    git = _tree_repo(tmp_path)
    reviewed = git("rev-parse", "HEAD^{tree}")
    (tmp_path / "tools" / "career_scanner" / "scanner.py").write_text("x = 2\n")
    git("commit", "-qam", "changed after review")
    _row(tmp_path, tree=reviewed, recorded="2099-01-01T00:00:00+00:00")
    v = g.check(tmp_path, _PUSH, since=0, tip=git("rev-parse", "HEAD"))
    assert v.blocked is True
    assert "different tree" in v.message


def test_a_matching_tree_with_uncovered_paths_blocks(tmp_path):
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), paths=["tools/todo_write.py"])
    v = g.check(tmp_path, _PUSH, since=0, tip=git("rev-parse", "HEAD"))
    assert v.blocked is True and "Uncovered" in v.message


def test_a_forged_tree_on_a_row_older_than_the_work_clears(tmp_path):
    """STATED BEHAVIOUR, not an accident. A row recorded BEFORE the pushed commit whose
    `tree` equals the tip's tree clears: tree identity means identical content, so the
    time is irrelevant by Nick's ruling. The gate cannot tell a forged `tree` from a real
    one, exactly as it cannot tell a forged `recorded` stamp today: both live in the same
    local, writable ledger, so this opens no hole the time rule did not already have."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"),
         recorded="2000-01-01T00:00:00+00:00")
    v = g.check(tmp_path, _PUSH, since=_FAR_FUTURE, tip=git("rev-parse", "HEAD"))
    assert v.blocked is False, v.message


@pytest.mark.parametrize("tip", [None, "0" * 40, "not-a-ref"])
def test_a_tree_row_covers_nothing_when_the_tip_tree_is_unknown(tmp_path, tip):
    """No tip, or one that does not resolve: the comparison cannot be made, and an
    unknown comparison is not a match."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), recorded="2099-01-01T00:00:00+00:00")
    assert g.check(tmp_path, _PUSH, since=0, tip=tip).blocked is True


@pytest.mark.parametrize("tree", [None, "", 42])
def test_a_tree_row_with_no_usable_tree_covers_nothing(tmp_path, tree):
    """codex_verify writes `tree: null` when it could not read the tree. That row is
    not legacy: it must not fall back to the time rule.
    The "" case is also the only test killing removal of the _SHA_RE check in
    blob_coverage: an empty tree makes the spec ":<path>", which git resolves to the
    INDEX, and on a clean checkout that equals the tip's blob (Fable r2 F3, S12). Keep it.
    """
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=tree, recorded="2099-01-01T00:00:00+00:00")
    assert g.check(tmp_path, _PUSH, since=0, tip=git("rev-parse", "HEAD")).blocked is True


def test_a_legacy_row_keeps_the_time_rule_when_a_tip_is_passed(tmp_path):
    git = _tree_repo(tmp_path)
    tip = git("rev-parse", "HEAD")
    _row(tmp_path, recorded="2099-01-01T00:00:00+00:00")
    assert g.check(tmp_path, _PUSH, since=0, tip=tip).blocked is False
    assert g.check(tmp_path, _PUSH, since=_FAR_FUTURE, tip=tip).blocked is True


def test_tree_and_legacy_rows_from_two_families_combine(tmp_path):
    """Coverage still accumulates across rows: one tree-keyed and one legacy row from
    different families meet a two-model tier together."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, paths=["CLAUDE.md"], model="codex", tree=git("rev-parse", "HEAD^{tree}"))
    _row(tmp_path, paths=["CLAUDE.md"], model="grok", recorded="2099-01-01T00:00:00+00:00")
    v = g.check(tmp_path, [("CLAUDE.md", 3, 1)], since=0, tip=git("rev-parse", "HEAD"))
    assert v.blocked is False, v.message


def test_cli_passes_the_tip_through(tmp_path):
    import subprocess
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    git("commit", "-q", "--amend", "-m", "re-commit")
    base = [sys.executable, str(REPO_ROOT / "tools" / "cross_model_gate.py"),
            "--repo-root", str(tmp_path), "--since", str(_FAR_FUTURE)]
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"}
    numstat = "200\t40\ttools/career_scanner/scanner.py\n"
    with_tip = subprocess.run(base + ["--tip", git("rev-parse", "HEAD")], input=numstat,
                              capture_output=True, text=True, env=env)
    without = subprocess.run(base, input=numstat, capture_output=True, text=True, env=env)
    assert with_tip.returncode == 0, with_tip.stderr
    assert without.returncode == 2


def test_the_hook_passes_the_pushed_tip_to_the_gate():
    hook = (REPO_ROOT / "tools" / "hooks" / "pre-push").read_text(encoding="utf-8")
    assert '--tip "$head"' in hook


@pytest.mark.parametrize("tip", [None, ""])
def test_no_tip_asks_git_nothing(tmp_path, monkeypatch, tip):
    import subprocess

    def boom(*a, **k):
        raise AssertionError("git was run for an empty tip")
    monkeypatch.setattr(subprocess, "run", boom)
    assert g.tip_tree(tmp_path, tip) is None


def test_a_matched_tree_row_is_not_also_judged_by_time(tmp_path):
    """A row whose tree matches is done: it neither falls into the time rule (no OLDER
    note for an old matched row) nor counts as a different tree."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"),
         recorded="2000-01-01T00:00:00+00:00")
    push = _PUSH + [("tools/career_scanner/other.py", 200, 40)]   # same tier, so relevant
    v = g.check(tmp_path, push, since=_FAR_FUTURE, tip=git("rev-parse", "HEAD"))
    assert v.blocked is True and "Uncovered" in v.message
    assert "OLDER" not in v.message and "different tree" not in v.message


# --- HOOK x GATE COMPATIBILITY (b2, 2026-11-16) -------------------------------
# The installed pre-push is ONE file shared by every worktree; each checkout runs its OWN
# gate. So all four pairings occur during a landing. Each test runs the REAL hook (bash)
# against a REAL gate: "old" is f58251d6, the last main before the tree key.

_OLD = "f58251d6"
_GATE_FILES = ("tools/cross_model_gate.py", "tools/inbox_lock.py", "tools/finding_write.py")
# What the gate imports since --base (2026-11-18). The old gate predates them.
_NEW_GATE_DEPS = ("tools/merge_chain.py", "tools/allowlist_merge.py", "tools/allowlist_write.py",
                  "tools/vault_paths.py")


def _old_source(path):
    import subprocess
    p = subprocess.run(["git", "show", f"{_OLD}:{path}"], cwd=REPO_ROOT,
                       capture_output=True, text=True)
    if p.returncode != 0:
        pytest.skip(f"{_OLD} is not in this clone's object store")
    return p.stdout


def _source(path, old):
    return _old_source(path) if old else (REPO_ROOT / path).read_text(encoding="utf-8")


def _hook_push(tmp_path, *, old_hook, old_gate, rows):
    """Commit a gate (old or new) into a fresh repo, then a qualifying change; write
    `rows` (callables of the tip's tree) to the ledger; run the hook on that push."""
    import subprocess
    repo = tmp_path / "repo"
    for f in _GATE_FILES:
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(_source(f, old_gate), encoding="utf-8")
    if not old_gate:
        for f in _NEW_GATE_DEPS:
            (repo / f).write_text(_source(f, False), encoding="utf-8")
    hook = tmp_path / "pre-push"
    hook.write_text(_source("tools/hooks/pre-push", old_hook), encoding="utf-8")
    git = _tree_repo(repo)                    # commits tools/career_scanner/scanner.py
    git("add", "-A")
    git("commit", "-qm", "gate")
    base = git("rev-parse", "HEAD")
    (repo / "tools" / "career_scanner" / "scanner.py").write_text(
        "".join(f"x{i} = {i}\n" for i in range(240)), encoding="utf-8")
    git("commit", "-qam", "work")
    head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    for make in rows:
        _row(repo, **make(tree))
    # The new hook's third gate (suite record, 2026-12-02) needs a PASS row for the pushed
    # tip; the old hook has no such gate. Seeded for both so only the cross-model gate differs.
    # suite_record imports inbox_lock.held_fd, which the old gate's inbox_lock predates; the
    # current inbox_lock only adds functions, and both hooks of a comparison get the same one.
    for f in ("tools/suite_record.py", "tools/stack_check.py", "tools/inbox_lock.py",
              "tools/outside_text.py"):
        (repo / f).write_text(_source(f, False), encoding="utf-8")
    (repo / "tools" / ".suite-ledger.jsonl").write_text(json.dumps(
        {"kind": "suite", "verdict": "pass", "tree": tree, "branch": "w", "base": base,
         "base_sha": base, "branch_tip": head, "merged_commit": head, "collected": 1,
         "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "duration_s": 1.0,
         "recorded_at": "2026-12-02T12:00:00+00:00", "tool_version": "fixture"}) + "\n",
        encoding="utf-8")
    p = subprocess.run(["bash", str(hook), "origin", "file:///elsewhere"], cwd=repo,
                       input=f"refs/heads/w {head} refs/heads/w {base}\n",
                       capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout + p.stderr


def _tree_row_older_than_the_work(tree):
    return {"tree": tree, "recorded": "2000-01-01T00:00:00+00:00"}


def _legacy_row(recorded):
    return lambda tree: {"recorded": recorded}


_LEDGERS = {
    "tree row, older than the work": [_tree_row_older_than_the_work],
    "legacy row, newer than the work": [_legacy_row("2099-01-01T00:00:00+00:00")],
    "legacy row, older than the work": [_legacy_row("2000-01-01T00:00:00+00:00")],
}


def test_new_hook_with_new_gate_is_tree_keyed(tmp_path):
    rc, out = _hook_push(tmp_path, old_hook=False, old_gate=False,
                         rows=[_tree_row_older_than_the_work])
    assert rc == 0, out


@pytest.mark.parametrize("ledger", list(_LEDGERS))
def test_new_hook_with_old_gate_behaves_exactly_as_the_old_hook(tmp_path, ledger):
    """The old gate has no --tip; the new hook must not pass one, so every verdict and
    message is the one today's hook produces on the same push and ledger."""
    new = _hook_push(tmp_path / "n", old_hook=False, old_gate=True, rows=_LEDGERS[ledger])
    old = _hook_push(tmp_path / "o", old_hook=True, old_gate=True, rows=_LEDGERS[ledger])
    assert "unrecognized arguments" not in new[1]
    assert new[0] == old[0]
    assert new[1].replace(str(tmp_path / "n"), "") == old[1].replace(str(tmp_path / "o"), "")


def test_old_hook_with_old_gate_is_unchanged(tmp_path):
    """Today's pairing, pinned: the time rule alone. A tree row is ignored by it."""
    assert _hook_push(tmp_path / "a", old_hook=True, old_gate=True,
                      rows=_LEDGERS["legacy row, newer than the work"])[0] == 0
    assert _hook_push(tmp_path / "b", old_hook=True, old_gate=True,
                      rows=_LEDGERS["legacy row, older than the work"])[0] != 0
    assert _hook_push(tmp_path / "c", old_hook=True, old_gate=True,
                      rows=[_tree_row_older_than_the_work])[0] != 0


def test_old_hook_with_new_gate_blocks_a_tree_keyed_push(tmp_path):
    """WHY install.sh comes BEFORE pushing this branch: the old hook passes no tip, so a
    tree row covers nothing, fail-closed. The block names the reason."""
    rc, out = _hook_push(tmp_path, old_hook=True, old_gate=False,
                         rows=[_tree_row_older_than_the_work])
    assert rc != 0
    assert "not given or did not resolve" in out


def _break_gate_help(monkeypatch):
    real = _source

    def broken_help(path, old):
        text = real(path, old)
        if path == "tools/cross_model_gate.py":
            text = text.replace("from __future__ import annotations\n",
                                "from __future__ import annotations\nimport sys as _s\n"
                                "if '--help' in _s.argv: _s.exit(3)\n", 1)
        return text
    monkeypatch.setitem(globals(), "_source", broken_help)


@pytest.mark.parametrize("ledger", ["tree row, older than the work",
                                    "legacy row, newer than the work"])
def test_a_failed_gate_probe_blocks(tmp_path, monkeypatch, ledger):
    """Nick, 2026-11-21 (option A): a gate whose `--help` fails is broken, not old (an old
    gate still prints help), so the hook BLOCKS. It used to pass no --tip and no --base and
    run the single-diff rule, which a legacy row newer than the work still cleared
    (Codex 2026-11-21 F1, Grok F1 on the docs branch)."""
    _break_gate_help(monkeypatch)
    rc, out = _hook_push(tmp_path, old_hook=False, old_gate=False, rows=[
        {"tree row, older than the work": _tree_row_older_than_the_work,
         "legacy row, newer than the work": _legacy_row("2099-01-01T00:00:00+00:00")}[ledger]])
    assert rc != 0, out
    assert "could not run tools/cross_model_gate.py --help" in out


# --- MERGE CHAIN (Nick, 2026-11-18: "No PRs") -------------------------------------
# A push of merge commits to main, built by land_branch.py --merge-push. With --base the
# gate checks each merge Mi on its own: the paths p1..Mi change must be covered by rows
# whose tree is p2's tree (the branch tip that was reviewed), at the full family rule.
# Only TREE rows count there. Anything that is not a verified chain (tools/merge_chain.py)
# gets today's rule over the whole push, which blocks a merge no row reviewed.
import subprocess as _sp  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "tools"))
import merge_chain as _mc  # noqa: E402


def _chain_repo(tmp_path):
    def git(*a):
        return _sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
                       cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("base\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    return git


def _branch(git, root, start, name, files):
    git("checkout", "-q", "-b", name, start)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git("add", "-A")
    git("commit", "-qm", name)
    tip = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    return tip


_BIG = "".join(f"x{i} = {i}\n" for i in range(200))


def _two_branch_chain(tmp_path):
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"tools/career_scanner/scanner.py": _BIG})
    t2 = _branch(git, tmp_path, base, "two", {"tools/report_extra.py": _BIG})
    m1 = _mc.build(tmp_path, base, t1, "one")
    m2 = _mc.build(tmp_path, m1, t2, "two")
    trees = {t: git("rev-parse", f"{t}^{{tree}}") for t in (t1, t2, m1, m2)}
    return git, base, t1, t2, m1, m2, trees


def test_merge_chain_covered_by_each_branch_tree_clears(tmp_path):
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"])
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is False, v and v.message
    assert "Fable" not in v.message


def test_merge_chain_second_branch_uncovered_blocks_naming_it(tmp_path):
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    v = g.check_chain(tmp_path, base, m2)
    assert v.blocked is True
    assert "tools/report_extra.py" in v.message and t2[:8] in v.message
    assert "P0" not in v.message and "more)" not in v.message


def test_merge_chain_row_for_the_wrong_branch_tree_does_not_cover(tmp_path):
    """A row about branch one's tree covers nothing in merge two, even for a path both
    touched: coverage is per merge, against that merge's own second parent."""
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py",
                                       "tools/report_extra.py"])
    assert g.check_chain(tmp_path, base, m2).blocked is True


def test_merge_chain_row_for_the_merge_tree_covers_only_by_content(tmp_path):
    """S12 (org 1e GO, 11-28): coverage is keyed by content, so a row on a merge tree
    covers a path exactly when that tree holds the branch tip's blob there. Until S12 this
    test asserted a merge-tree row covers nothing, which tree keying implied. The guard it
    kept moves to content: one changed byte at the branch tip and the row covers nothing."""
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[m1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[m2], paths=["tools/report_extra.py"])
    assert g.check_chain(tmp_path, base, m2).blocked is False
    t2b = _branch(git, tmp_path, t2, "two-b", {"tools/report_extra.py": _BIG + "#\n"})
    m2b = _mc.build(tmp_path, m1, t2b, "two-b")
    assert g.check_chain(tmp_path, base, m2b).blocked is True


def test_merge_chain_ignores_legacy_time_rows(tmp_path):
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, paths=["tools/career_scanner/scanner.py", "tools/report_extra.py"],
         recorded="2099-01-01T00:00:00+00:00")
    assert g.check_chain(tmp_path, base, m2).blocked is True


def test_merge_chain_needs_the_full_family_rule(tmp_path):
    """CLAUDE.md is tier 2: two outside families on the branch's tree, per merge."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"CLAUDE.md": "rule\n"})
    m1 = _mc.build(tmp_path, base, t1, "one")
    tree1 = git("rev-parse", f"{t1}^{{tree}}")
    _row(tmp_path, tree=tree1, paths=["CLAUDE.md"], model="codex")
    assert g.check_chain(tmp_path, base, m1).blocked is True
    _row(tmp_path, tree=tree1, paths=["CLAUDE.md"], model="grok")
    assert g.check_chain(tmp_path, base, m1).blocked is False


def test_merge_chain_open_p0_on_a_changed_path_blocks(tmp_path):
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"])
    _row(tmp_path, paths=["tools/report_extra.py"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x", "location": "a:1"}])
    v = g.check_chain(tmp_path, base, m2)
    assert v.blocked is True and "P0" in v.message
    assert "Not covered" not in v.message


def test_merge_chain_open_p0_on_a_small_change_blocks(tmp_path):
    """A merge too small to need review still cannot carry a path with an open P0."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"notes.txt": "tiny\n"})
    m1 = _mc.build(tmp_path, base, t1, "one")
    assert g.check_chain(tmp_path, base, m1).blocked is False
    _row(tmp_path, paths=["notes.txt"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x", "location": "a:1"}])
    assert g.check_chain(tmp_path, base, m1).blocked is True


def _small(k):
    return "".join(f"y{i} = {i}\n" for i in range(k))


def _small_chain(tmp_path, files):
    """One branch per file, each too small to need review on its own."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    cur, tips = base, {}
    for path, text in files.items():
        tip = _branch(git, tmp_path, base, path.replace("/", "-"), {path: text})
        cur = _mc.build(tmp_path, cur, tip, path)
        tips[path] = tip
    return git, base, tips, cur


def test_merge_chain_small_merges_that_add_up_to_a_large_change_block(tmp_path):
    """Grok 2026-11-19 F1: two 80-line branches each pass alone, but the push is a
    160-line code change, which check() blocks. Each merge's share must be reviewed."""
    git, base, tips, tip = _small_chain(tmp_path, {"tools/a.py": _small(80),
                                                   "tools/b.py": _small(80)})
    assert not g.qualifies([("tools/a.py", 80, 0)]).qualified
    v = g.check_chain(tmp_path, base, tip)
    assert v.blocked is True
    assert "tools/a.py" in v.message and "tools/b.py" in v.message
    for path, t in tips.items():
        _row(tmp_path, tree=git("rev-parse", f"{t}^{{tree}}"), paths=[path])
    assert g.check_chain(tmp_path, base, tip).blocked is False


def test_merge_chain_small_merges_that_add_up_to_a_broad_change_block(tmp_path):
    files = {f"tools/t{i}.py": _small(11) for i in range(6)}
    git, base, tips, tip = _small_chain(tmp_path, files)
    v = g.check_chain(tmp_path, base, tip)
    assert v.blocked is True and "tools/t5.py" in v.message


def test_merge_chain_open_p0_on_a_path_only_an_earlier_merge_changes_blocks(tmp_path):
    """Grok 2026-11-19 F2: merge one adds a file, merge two removes it, so base..tip is
    empty; the P0 path is still changed by a commit this push sends."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    add = _branch(git, tmp_path, base, "add", {"notes.txt": "tiny\n"})
    git("checkout", "-q", "-b", "drop", add)
    git("rm", "-q", "notes.txt")
    git("commit", "-qm", "drop")
    drop = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    m1 = _mc.build(tmp_path, base, add, "add")
    m2 = _mc.build(tmp_path, m1, drop, "drop")
    assert git("diff", "--numstat", base, m2) == ""
    assert g.check_chain(tmp_path, base, m2).blocked is False
    _row(tmp_path, paths=["notes.txt"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x", "location": "a:1"}])
    v = g.check_chain(tmp_path, base, m2)
    assert v.blocked is True and "P0" in v.message


def test_not_a_chain_returns_none_so_the_caller_falls_back(tmp_path):
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"a.txt": "a\n"})
    assert g.check_chain(tmp_path, base, t1) is None          # not a merge
    sneak = _branch(git, tmp_path, t1, "sneak", {"evil.txt": "x\n"})
    bad = git("commit-tree", git("rev-parse", f"{sneak}^{{tree}}"), "-p", base, "-p", t1,
              "-m", "m")
    assert g.check_chain(tmp_path, base, bad) is None         # merge adds content


def test_corrupt_ledger_blocks_a_chain(tmp_path):
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"])
    with g.ledger_path(tmp_path).open("a") as fh:
        fh.write("{not json\n")
    assert g.check_chain(tmp_path, base, m2).blocked is True


def _chain_cli(tmp_path, *args, numstat=""):
    return _sp.run([sys.executable, str(REPO_ROOT / "tools" / "cross_model_gate.py"),
                    "--repo-root", str(tmp_path), *args], input=numstat,
                   capture_output=True, text=True,
                   env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})


def test_cli_base_clears_a_covered_chain_and_blocks_without_base(tmp_path):
    """Without --base the push is judged whole by check(). Since S12 that judges content,
    so branch-tip rows cover the unchanged merge; a merge commit that edits a reviewed
    file by hand (here, an amend of the last merge) changes its blob and still blocks."""
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"])
    numstat = git("diff", "--numstat", base, m2) + "\n"
    ok = _chain_cli(tmp_path, "--since", str(_FAR_FUTURE), "--tip", m2, "--base", base,
              numstat=numstat)
    assert ok.returncode == 0, ok.stderr
    no_base = _chain_cli(tmp_path, "--since", str(_FAR_FUTURE), "--tip", m2, numstat=numstat)
    assert no_base.returncode == 0, no_base.stderr
    git("checkout", "-q", "--detach", m2)
    (tmp_path / "tools" / "report_extra.py").write_text(_BIG + "#\n")
    git("commit", "-q", "-a", "--amend", "--no-edit")
    hand = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    numstat = git("diff", "--numstat", base, hand) + "\n"
    edited = _chain_cli(tmp_path, "--since", str(_FAR_FUTURE), "--tip", hand, numstat=numstat)
    assert edited.returncode == 2 and "tools/report_extra.py" in edited.stderr


def test_cli_base_on_a_non_chain_keeps_todays_rule(tmp_path):
    """A plain branch push with --base: today's verdict, unchanged."""
    git = _tree_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    (tmp_path / "tools" / "career_scanner" / "scanner.py").write_text(_BIG)
    git("commit", "-qam", "work")
    head = git("rev-parse", "HEAD")
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    numstat = git("diff", "--numstat", base, head) + "\n"
    r = _chain_cli(tmp_path, "--since", str(_FAR_FUTURE), "--tip", head, "--base", base,
             numstat=numstat)
    assert r.returncode == 0, r.stderr


def test_cli_help_advertises_base():
    r = _sp.run([sys.executable, str(REPO_ROOT / "tools" / "cross_model_gate.py"), "--help"],
                capture_output=True, text=True)
    assert "--base" in r.stdout


def test_the_hook_passes_base_behind_a_help_probe():
    hook = (REPO_ROOT / "tools" / "hooks" / "pre-push").read_text(encoding="utf-8")
    assert "*--base*" in hook and '--base "$base"' in hook


def test_merge_chain_lists_six_uncovered_paths_and_counts_the_rest(tmp_path):
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {f"tools/extra_{i}.py": _BIG for i in range(8)})
    m1 = _mc.build(tmp_path, base, t1, "one")
    msg = g.check_chain(tmp_path, base, m1).message
    assert "(+2 more)" in msg and msg.count("tools/extra_") == 6


def test_merge_chain_whose_diff_git_cannot_read_blocks(tmp_path, monkeypatch):
    """A verified chain whose diff fails is blocked here, not handed back to check()."""
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)

    def boom(*a, **k):
        raise _mc.ChainError("git diff failed")
    monkeypatch.setattr(_mc, "numstat", boom)
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is True and "could not be read" in v.message


def test_merge_chain_reports_the_fable_standin(tmp_path, monkeypatch):
    """Same family rule as check(), including the (expired) Grok-outage exception."""
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"CLAUDE.md": "rule\n"})
    m1 = _mc.build(tmp_path, base, t1, "one")
    tree1 = git("rev-parse", f"{t1}^{{tree}}")
    _row(tmp_path, tree=tree1, paths=["CLAUDE.md"], model="codex")
    _row(tmp_path, tree=tree1, paths=["CLAUDE.md"], model="fable")
    v = g.check_chain(tmp_path, base, m1)
    assert v.blocked is False and "Fable standing in for Grok" in v.message


def _drop_chain(tmp_path):
    """A chain whose merges add a file and then remove it: the net diff is empty."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    add = _branch(git, tmp_path, base, "add", {"tools/uncovered.py": _BIG})
    git("checkout", "-q", "-b", "drop", add)
    git("rm", "-q", "tools/uncovered.py")
    git("commit", "-qm", "drop")
    drop = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    m1 = _mc.build(tmp_path, base, add, "add")
    m2 = _mc.build(tmp_path, m1, drop, "drop")
    return base, m2


def _fail_merge_tree(monkeypatch):
    real = _mc._git

    def fake(root, *args, **kw):
        if "merge-tree" in args:
            return _sp.CompletedProcess(args, 128, "", "forced failure")
        return real(root, *args, **kw)
    monkeypatch.setattr(_mc, "_git", fake)


def test_merge_chain_git_failure_blocks_not_falls_back(tmp_path, monkeypatch):
    """Grok 10.F3 (Nick, 2026-11-21, option A): a git failure while walking the chain is
    not "not a chain". Falling back to check() on an empty net diff cleared the push."""
    base, m2 = _drop_chain(tmp_path)
    _fail_merge_tree(monkeypatch)
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is True
    assert "could not be read" in v.message and "forced failure" in v.message


def test_main_blocks_a_merge_chain_git_failure_with_a_message(tmp_path, monkeypatch, capsys):
    base, m2 = _drop_chain(tmp_path)
    _fail_merge_tree(monkeypatch)
    monkeypatch.delenv("CODEX_VERIFY_WAIVE", raising=False)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(""))
    rc = g.main(["--repo-root", str(tmp_path), "--base", base, "--tip", m2, "--since", "0"])
    assert rc == 2
    assert "merge chain could not be read" in capsys.readouterr().err


def test_merge_chain_git_that_cannot_start_blocks(tmp_path, monkeypatch):
    """Codex 2026-11-21 F2: an OSError launching git is a GitError, so it blocks."""
    base, m2 = _drop_chain(tmp_path)

    def boom(*a, **k):
        raise OSError(24, "Too many open files")
    monkeypatch.setattr(_mc.subprocess, "run", boom)
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is True
    assert "could not run" in v.message and "Too many open files" in v.message


def test_merge_chain_git_that_cannot_start_while_diffing_blocks(tmp_path, monkeypatch):
    """Codex 2026-11-21 r2 F1: a launch failure in the diff phase, after walk() succeeds,
    escaped check_chain as GitError instead of returning a block."""
    base, m2 = _drop_chain(tmp_path)
    real = _mc._git

    def fake(root, *args, **kw):
        if "diff" in args:
            raise _mc.GitError("git diff could not run: [Errno 24] Too many open files")
        return real(root, *args, **kw)
    monkeypatch.setattr(_mc, "_git", fake)
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is True
    assert "diff could not be read" in v.message and "Too many open files" in v.message


def test_merge_chain_with_a_non_utf8_path_blocks_not_crashes(tmp_path):
    """Codex 2026-11-21 r3 F1: git prints raw pathname bytes under core.quotepath=off, and
    decoding them as UTF-8 raised UnicodeDecodeError out of check_chain. Built with plumbing,
    since the filesystem need not accept such a name."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    blob = _sp.run(["git", "hash-object", "-w", "--stdin"], cwd=tmp_path, input=_BIG.encode(),
                   capture_output=True, check=True).stdout.decode().strip()
    def mktree(listing: bytes) -> bytes:
        return _sp.run(["git", "mktree"], cwd=tmp_path, input=listing,
                       capture_output=True, check=True).stdout.strip()
    sub = mktree(b"100644 blob " + blob.encode() + b"\tbad\xff.py\n")
    listing = _sp.run(["git", "ls-tree", base], cwd=tmp_path, capture_output=True,
                      check=True).stdout + b"040000 tree " + sub + b"\ttools\n"
    tree = mktree(listing).decode()
    tip = git("commit-tree", tree, "-p", base, "-m", "bad name")
    merge = _mc.build(tmp_path, base, tip, "bad name")
    v = g.check_chain(tmp_path, base, merge)
    assert v is not None and v.blocked is True


def test_merge_chain_with_a_missing_branch_tip_object_blocks(tmp_path):
    """Grok 2026-11-21 gate-fixes r1 F1: an add-then-drop chain whose add tip's object is
    gone read as "not a chain", and the empty net diff then cleared the push."""
    base, m2 = _drop_chain(tmp_path)
    add = _sp.run(["git", "rev-parse", "add"], cwd=tmp_path, capture_output=True,
                  text=True, check=True).stdout.strip()
    (tmp_path / ".git" / "objects" / add[:2] / add[2:]).unlink()
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is True
    assert "could not be read" in v.message


# --- MERGED item 3 (parked 924.F2, 34.F3): one family is one family ------------------
# 14.F1 (a waiver row counted as coverage) is NOT fixed here: its parking reason says
# whether a waiver confers coverage is a design call, and two 2026-09-06 tests record
# that it does. Filed for Nick instead.

def test_family_spelling_is_case_insensitive():
    """924.F2: "OpenAI" and "openai" are one provider. Counting them as two let one
    provider clear a two-family tier."""
    assert g.row_model({"family": "OpenAI"}) == g.row_model({"family": "openai"}) == "openai"
    assert g.row_model({"model": "Codex"}) == "openai"


def test_gpt5_label_maps_to_openai():
    """34.F3: a row labelled gpt5 with no family is OpenAI, not a family of its own."""
    assert g.row_model({"model": "gpt5"}) == "openai"
    assert "gpt5" not in g.LEGACY_MODEL_FAMILIES, "the parity-tested map stays wired-only"



# --- S12 (11-29 swarm): coverage keyed by content, P0s charged by the finding's file -----
#
# Tree keying voided every review of a byte-identical file the moment any later commit
# landed (S10 76b77d41, S3 5c567c21, S6 b60dbf45, S2 f172a96f: a Grok + Fable pair each).
# A tree row whose tree differs from the tip now still covers path p when the reviewed
# tree and the tip hold the SAME blob at p. Everything else fails closed: a changed blob,
# a path missing at the tip, a row tree git cannot resolve.

def _commit(git, root, files, msg):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git("add", "-A")
    git("commit", "-qm", msg)
    return git("rev-parse", "HEAD")


def test_a_tests_only_commit_after_the_review_still_covers_the_unchanged_file(tmp_path):
    """RED before S12: the tests-only commit gave the tip a new tree, voiding the row."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    tip = _commit(git, tmp_path, {"tests/scripts/test_extra.py": "def test_x(): pass\n"},
                  "tests only")
    v = g.check(tmp_path, _PUSH, since=_FAR_FUTURE, tip=tip)
    assert v.blocked is False, v.message


def test_a_one_byte_change_after_the_review_still_blocks(tmp_path):
    """Planted control (org 1e): a row on an older tree whose blob at p differs by one
    byte must not cover p, even alongside an unrelated commit and a recent stamp."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"),
         recorded="2099-01-01T00:00:00+00:00")
    _commit(git, tmp_path, {"tools/career_scanner/scanner.py": "x = 1 \n"}, "one byte")
    tip = _commit(git, tmp_path, {"tests/scripts/test_extra.py": "pass\n"}, "tests")
    v = g.check(tmp_path, _PUSH, since=0, tip=tip)
    assert v.blocked is True
    assert "tools/career_scanner/scanner.py" in v.message


def test_blob_coverage_is_per_path_not_per_row(tmp_path):
    """One row reviewed two files; one changed since. Only the unchanged one is covered."""
    git = _tree_repo(tmp_path)
    _commit(git, tmp_path, {"tools/other_tool.py": "y = 1\n"}, "second file")
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"),
         paths=["tools/career_scanner/scanner.py", "tools/other_tool.py"])
    tip = _commit(git, tmp_path, {"tools/other_tool.py": "y = 2\n"}, "change one")
    v = g.check(tmp_path, _PUSH + [("tools/other_tool.py", 200, 40)], since=0, tip=tip)
    assert v.blocked is True
    assert "Uncovered: tools/other_tool.py" in v.message
    assert "scanner.py" not in v.message.split("Uncovered:")[1].split("\n")[0]


def test_a_path_deleted_after_the_review_is_not_covered_by_its_old_blob(tmp_path):
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    git("rm", "-q", "tools/career_scanner/scanner.py")
    _commit(git, tmp_path, {"README.md": "x\n"}, "delete")
    v = g.check(tmp_path, _PUSH, since=0, tip=git("rev-parse", "HEAD"))
    assert v.blocked is True


def test_a_row_tree_git_cannot_resolve_covers_nothing(tmp_path):
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree="f" * 40, recorded="2099-01-01T00:00:00+00:00")
    v = g.check(tmp_path, _PUSH, since=0, tip=git("rev-parse", "HEAD"))
    assert v.blocked is True


def test_blob_coverage_still_needs_the_family_rule(tmp_path):
    """CLAUDE.md is tier 2. Two families reviewing the same blob on two different trees
    combine; one family on its own does not clear."""
    git = _tree_repo(tmp_path)
    _commit(git, tmp_path, {"CLAUDE.md": "rule\n"}, "rule")
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), paths=["CLAUDE.md"], model="codex")
    tip = _commit(git, tmp_path, {"tests/scripts/test_a.py": "pass\n"}, "tests")
    push = [("CLAUDE.md", 1, 0)]
    assert g.check(tmp_path, push, since=0, tip=tip).blocked is True
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), paths=["CLAUDE.md"], model="grok")
    tip2 = _commit(git, tmp_path, {"tests/scripts/test_b.py": "pass\n"}, "more tests")
    v = g.check(tmp_path, push, since=0, tip=tip2)
    assert v.blocked is False, v.message


def test_blob_coverage_needs_a_tip(tmp_path):
    """No tip, nothing to compare against: a tree row covers nothing (unchanged rule)."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    assert g.check(tmp_path, _PUSH, since=0, tip=None).blocked is True


def test_merge_chain_branch_with_a_tests_only_commit_after_review_clears(tmp_path):
    """RED before S12: the branch tip moved past the reviewed tree by a tests-only commit."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"tools/career_scanner/scanner.py": _BIG})
    reviewed = git("rev-parse", f"{t1}^{{tree}}")
    git("checkout", "-q", "one")
    t1b = _commit(git, tmp_path, {"tests/scripts/test_one.py": "pass\n"}, "tests")
    git("checkout", "-q", "main")
    m1 = _mc.build(tmp_path, base, t1b, "one")
    _row(tmp_path, tree=reviewed, paths=["tools/career_scanner/scanner.py"])
    v = g.check_chain(tmp_path, base, m1)
    assert v is not None and v.blocked is False, v and v.message


def test_merge_chain_one_byte_change_after_review_blocks(tmp_path):
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"tools/career_scanner/scanner.py": _BIG})
    reviewed = git("rev-parse", f"{t1}^{{tree}}")
    git("checkout", "-q", "one")
    t1b = _commit(git, tmp_path, {"tools/career_scanner/scanner.py": _BIG + "\n"}, "byte")
    git("checkout", "-q", "main")
    m1 = _mc.build(tmp_path, base, t1b, "one")
    _row(tmp_path, tree=reviewed, paths=["tools/career_scanner/scanner.py"])
    v = g.check_chain(tmp_path, base, m1)
    assert v.blocked is True and "tools/career_scanner/scanner.py" in v.message


# A P0 is charged to a push only when the finding's OWN file is pushed. Until S12 it was
# charged on any path its review run named: S1's 1818.F1 (tools/design_checklist.py)
# blocked S3 because both branches touched tools/mutation-allow.json.

_DC, _ALLOW = "tools/design_checklist.py", "tools/mutation-allow.json"


def _shared_run_p0(tmp_path, location=f"{_DC}:303"):
    _row(tmp_path, paths=[_DC, _ALLOW],
         findings=[{"id": "F1", "severity": "P0", "summary": "x", "location": location}])


def test_a_P0_on_a_file_outside_the_push_does_not_block(tmp_path):
    """RED before S12."""
    _shared_run_p0(tmp_path)
    v = g.check(tmp_path, [(_ALLOW, 3, 0)], since=0)
    assert v.blocked is False, v.message


def test_a_P0_on_a_pushed_file_still_blocks(tmp_path):
    _shared_run_p0(tmp_path)
    v = g.check(tmp_path, [(_DC, 3, 0), (_ALLOW, 3, 0)], since=0)
    assert v.blocked is True and "1.F1" in v.message


@pytest.mark.parametrize("location", ["", "  ", None, "SLIDES:47", "tools/elsewhere.py:3"])
def test_a_P0_whose_location_names_no_run_path_blocks_on_every_run_path(tmp_path, location):
    """Fails closed: when the finding's file cannot be placed among its run's paths, the
    P0 is charged as before, to every path of the run."""
    _shared_run_p0(tmp_path, location=location)
    v = g.check(tmp_path, [(_ALLOW, 3, 0)], since=0)
    assert v.blocked is True and "1.F1" in v.message


@pytest.mark.parametrize("location", [f"{_ALLOW}:2, {_DC}:303", f"`{_DC}:303` and `{_ALLOW}`",
                                      f"{_DC}:303-310; {_ALLOW}:1"])
def test_a_P0_located_in_two_run_files_blocks_either(tmp_path, location):
    _shared_run_p0(tmp_path, location=location)
    assert g.check(tmp_path, [(_ALLOW, 3, 0)], since=0).blocked is True
    assert g.check(tmp_path, [(_DC, 3, 0)], since=0).blocked is True


def test_a_P0_location_prefix_of_a_longer_name_is_not_that_file(tmp_path):
    """tools/design_checklist.py.bak is not tools/design_checklist.py."""
    _row(tmp_path, paths=[_DC, _ALLOW, _DC + ".bak"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x",
                    "location": f"{_DC}.bak:3"}])
    assert g.check(tmp_path, [(_DC, 3, 0)], since=0).blocked is False
    assert g.check(tmp_path, [(_DC + ".bak", 3, 0)], since=0).blocked is True


def test_merge_chain_P0_on_a_file_outside_the_chain_does_not_block(tmp_path):
    """RED before S12: S3's 1754.F1 on docs/tools-reference.md blocked S10 this way."""
    git = _chain_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    t1 = _branch(git, tmp_path, base, "one", {"notes.txt": "tiny\n"})
    m1 = _mc.build(tmp_path, base, t1, "one")
    _row(tmp_path, paths=["notes.txt", "docs/tools-reference.md"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x",
                    "location": "docs/tools-reference.md:40"}])
    assert g.check_chain(tmp_path, base, m1).blocked is False


# --- S12 round 2: review findings on eaf4da0d ----------------------------------------

def test_a_location_naming_one_run_file_exactly_and_another_inexactly_blocks_both(tmp_path):
    """Fable r1 F1 (P1): the inexact path-looking token must not be dropped silently."""
    _shared_run_p0(tmp_path,
                   location="tools/design_checklist.py:303 (entry in mutation-allow.json:2)")
    assert g.check(tmp_path, [(_ALLOW, 3, 0)], since=0).blocked is True
    assert g.check(tmp_path, [(_DC, 3, 0)], since=0).blocked is True


def test_a_location_naming_only_real_run_paths_still_charges_narrowly(tmp_path):
    """Org 67's control for the F1 fix: every path-looking token is a run path, so the
    charge stays on those files and a push of the run's other file clears."""
    _row(tmp_path, paths=[_DC, _ALLOW, "tools/other_tool.py"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x",
                    "location": f"{_DC}:303 and tools/other_tool.py:9 (see line 4)"}])
    assert g.check(tmp_path, [(_ALLOW, 3, 0)], since=0).blocked is False
    assert g.check(tmp_path, [("tools/other_tool.py", 3, 0)], since=0).blocked is True
    assert g.check(tmp_path, [(_DC, 3, 0)], since=0).blocked is True


@pytest.mark.parametrize("location", [f"`{_DC}:303`", f"'{_DC}:303'", f"({_DC}:303)",
                                      f"[{_DC}:303]", f"\"{_DC}\":303", f"{_DC}:303,",
                                      f"see;{_DC}:303"])
def test_a_delimited_single_file_location_does_not_charge_the_other_run_file(tmp_path,
                                                                            location):
    """Fable r1 F2: each delimiter class must split, or the P0 falls back and blocks."""
    _shared_run_p0(tmp_path, location=location)
    v = g.check(tmp_path, [(_ALLOW, 3, 0)], since=0)
    assert v.blocked is False, v.message


def test_a_path_absent_from_both_the_row_tree_and_the_tip_is_not_covered(tmp_path):
    """Grok r1 F1: None == None must not count as the same blob."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), paths=["tools/ghost.py"])
    tip = _commit(git, tmp_path, {"tests/scripts/test_extra.py": "pass\n"}, "tests")
    v = g.check(tmp_path, [("tools/ghost.py", 0, 200)], since=0, tip=tip)
    assert v.blocked is True


def test_a_failed_run_tree_row_does_not_cover_by_blob(tmp_path):
    """Grok r1 F2: row_is_usable gates the blob path too."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"), verified=False)
    tip = _commit(git, tmp_path, {"tests/scripts/test_extra.py": "pass\n"}, "tests")
    assert g.check(tmp_path, _PUSH, since=0, tip=tip).blocked is True
    _row(tmp_path, tree=git("rev-parse", f"{tip}~1^{{tree}}"))
    assert g.check(tmp_path, _PUSH, since=0, tip=tip).blocked is False


def test_a_row_that_covered_one_path_by_blob_still_notes_the_other(tmp_path):
    """Fable r1 F4: the 'different tree' note survives a partial blob match."""
    git = _tree_repo(tmp_path)
    _commit(git, tmp_path, {"tools/other_tool.py": "y = 1\n"}, "second file")
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"),
         paths=["tools/career_scanner/scanner.py", "tools/other_tool.py"])
    tip = _commit(git, tmp_path, {"tools/other_tool.py": "y = 2\n"}, "change one")
    v = g.check(tmp_path, _PUSH + [("tools/other_tool.py", 200, 40)], since=0, tip=tip)
    assert v.blocked is True and "different tree" in v.message


# --- S12 round 3 candidate: narrow only when no other run file is mentioned ------------

@pytest.mark.parametrize("location", [
    "tools/cross_model_gate.py:1131 and pre-push:119",          # Fable r2 F1
    "tools/cross_model_gate.py:303|tools/hooks/pre-push:2",      # Fable r2 F2
    "tools/cross_model_gate.py:303 -> pre-push:2",
    "tools/cross_model_gate.py:303 – tools/hooks/pre-push:2",
    "tools/cross_model_gate.py:303 and pre-push#L2",             # Grok r2 F1
    "tools/cross_model_gate.py:303 (the PRE-PUSH hook)",
])
def test_a_second_run_file_named_in_any_shape_is_still_charged(tmp_path, location):
    run = ["tools/cross_model_gate.py", "tools/hooks/pre-push"]
    _row(tmp_path, paths=run, findings=[{"id": "F1", "severity": "P0", "summary": "x",
                                         "location": location}])
    # Both paths are enforcement assets, so the push also needs a review; the assertion
    # is on the P0 address, which only the finding charge puts in the message.
    for pushed in run:
        v = g.check(tmp_path, [(pushed, 3, 0)], since=0)
        assert v.blocked is True and "1.F1" in v.message, (pushed, v.message)


@pytest.mark.parametrize("location", ["mutation-allow.json#L2 and tools/design_checklist.py",
                                      f"{_DC}:303|{_ALLOW}:2"])
def test_basename_and_joiner_shapes_with_the_other_named_file(tmp_path, location):
    _shared_run_p0(tmp_path, location=location)
    v = g.check(tmp_path, [(_ALLOW, 3, 0)], since=0)
    assert v.blocked is True and "1.F1" in v.message


def test_a_same_basename_in_another_directory_is_not_a_mention_of_itself(tmp_path):
    """Removing the exactly named path first: run [tools/a/x.py, tools/b/y.py], location
    'tools/a/x.py:3' mentions x.py only through the named path, so y.py is not charged."""
    _row(tmp_path, paths=["tools/a/x.py", "tools/b/y.py"],
         findings=[{"id": "F1", "severity": "P0", "summary": "x", "location": "tools/a/x.py:3"}])
    assert g.check(tmp_path, [("tools/b/y.py", 3, 0)], since=0).blocked is False


def test_a_misspelled_other_file_token_still_charges_every_run_path(tmp_path):
    """Fable r3 F1: kills deleting the path-looking-token fallback in finding_files. The
    second file is misspelled (underscore), so its basename never appears and only the
    path-looking token outside the run can widen the charge."""
    _shared_run_p0(tmp_path, location=f"{_DC}:303 (entry in tools/mutation_allow.json:2)")
    v = g.check(tmp_path, [(_ALLOW, 3, 0)], since=0)
    assert v.blocked is True and "1.F1" in v.message, v.message


# --- S12 mutation survivors (org 67 ruling): killing tests for blob_ids and the note ---
# The narrowed tool run on 354d3a05 left these lines with surviving mutants. Each test
# names the mutant it kills.

def test_blob_ids_returns_a_dict_for_a_spec_it_cannot_ask_about(tmp_path):
    """Kills RETURN_NONE at `if not ask: return out`: a spec with a newline is never sent
    (the batch protocol is line-based), and the caller still gets a dict of None."""
    _tree_repo(tmp_path)
    assert g.blob_ids(tmp_path, ["HEAD:a\nb"]) == {"HEAD:a\nb": None}


def test_blob_ids_returns_a_dict_when_git_cannot_start(tmp_path, monkeypatch):
    """Kills RETURN_NONE in the OSError branch."""
    import subprocess

    def boom(*a, **k):
        raise OSError("no git")
    monkeypatch.setattr(subprocess, "run", boom)
    assert g.blob_ids(tmp_path, ["HEAD:x.py"]) == {"HEAD:x.py": None}


def test_blob_ids_returns_a_dict_when_git_fails(tmp_path, monkeypatch):
    """Kills RETURN_NONE after a non-zero git exit."""
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 128, stdout="", stderr="fatal"))
    assert g.blob_ids(tmp_path, ["HEAD:x.py"]) == {"HEAD:x.py": None}


def test_blob_ids_trusts_no_line_when_git_answers_a_different_count(tmp_path, monkeypatch):
    """Kills IF_FALSE on the line-count check: one answer for two questions cannot be
    paired to its spec, so neither gets a blob id."""
    import subprocess
    sha = "a" * 40
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, stdout=f"{sha} blob\n", stderr=""))
    assert g.blob_ids(tmp_path, ["HEAD:x.py", "HEAD:y.py"]) == {"HEAD:x.py": None,
                                                                "HEAD:y.py": None}


def test_blob_ids_gives_no_id_for_a_missing_path_or_a_directory(tmp_path):
    """Kills IF_TRUE on the blob/sha check: git answers '<spec> missing' for a missing
    path and '<id> tree' for a directory; neither is a blob."""
    _tree_repo(tmp_path)
    got = g.blob_ids(tmp_path, ["HEAD:nope.py", "HEAD:tools"])
    assert got == {"HEAD:nope.py": None, "HEAD:tools": None}


def test_a_row_that_blob_covered_all_its_paths_adds_no_different_tree_note(tmp_path):
    """Kills DROP_CALL on `used...add(pth)` and IF_TRUE on the note's subset check: the
    row on the old tree covered scanner.py fully by content, so the block (for a file no
    row reviewed) must not blame 'a different tree'."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    tip = _commit(git, tmp_path, {"tools/other_tool.py": "y = 1\n"}, "new file")
    v = g.check(tmp_path, _PUSH + [("tools/other_tool.py", 200, 0)], since=0, tip=tip)
    assert v.blocked is True and "Uncovered: tools/other_tool.py" in v.message
    assert "different tree" not in v.message, v.message


def test_an_empty_tip_covers_nothing_even_when_the_index_holds_a_reviewed_blob(tmp_path):
    """Kills IF_FALSE on blob_coverage's `if not target or not target_tree:` guard (survived
    step 3 of the S12 mutation runs over every gate test file). With tip == "" the spec
    would be ":<path>", which git resolves to the INDEX; here the index copy equals the
    reviewed blob, so only the guard stops an empty tip from being covered."""
    git = _tree_repo(tmp_path)
    _row(tmp_path, tree=git("rev-parse", "HEAD^{tree}"))
    _commit(git, tmp_path, {"tests/scripts/test_extra.py": "pass\n"}, "tests")
    # The kill depends on the INDEX copy equalling the reviewed blob (Fable narrow on
    # ec16af03, F2): assert that, not only that ":<path>" resolves.
    reviewed = git("rev-parse", "HEAD~1^{tree}")
    p = "tools/career_scanner/scanner.py"
    ids = g.blob_ids(tmp_path, [f":{p}", f"{reviewed}:{p}"])
    assert ids[f":{p}"] is not None and ids[f":{p}"] == ids[f"{reviewed}:{p}"]
    assert g.check(tmp_path, _PUSH, since=0, tip="").blocked is True


def test_blob_coverage_reports_only_the_paths_it_was_asked_about(tmp_path):
    """Kills IF_TRUE on blob_coverage's `isinstance(pth, str) and pth in want` filter (S12
    step 3 survivor; its allowlist entry was withdrawn after Fable's narrow pass on
    ec16af03, F1: the mutant changes blob_coverage's own return). A row on an older tree
    names two unchanged files; asked about one, blob_coverage must report only that one,
    in cov and in the row's covered paths."""
    git = _tree_repo(tmp_path)
    _commit(git, tmp_path, {"tools/other_tool.py": "y = 1\n"}, "second file")
    old_tree = git("rev-parse", "HEAD^{tree}")
    tip = _commit(git, tmp_path, {"tests/scripts/test_extra.py": "pass\n"}, "tests")
    row = {"recorded": "2026-09-03T10:00:00+00:00", "model": "grok", "tree": old_tree,
           "paths": ["tools/career_scanner/scanner.py", "tools/other_tool.py"],
           "findings": [], "waived": False}
    cov, used = g.blob_coverage(tmp_path, [row], tip, git("rev-parse", f"{tip}^{{tree}}"),
                                {"tools/career_scanner/scanner.py"})
    assert set(cov) == {"tools/career_scanner/scanner.py"}, cov
    assert used == {0: {"tools/career_scanner/scanner.py"}}, used


# --- standin-1205 mutation survivors (2026-11-29): the chain path, the fallback, a bare call ---

def _sole_chain(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "WIRED_MODELS", ("codex", "grok", "fable"))
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"], model="fable")
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"], model="fable")
    return base, m2


def test_a_sole_cleared_chain_push_is_recorded_once(tmp_path, monkeypatch):
    base, m2 = _sole_chain(tmp_path, monkeypatch)
    v = g.check_chain(tmp_path, base, m2, record=True)
    assert v is not None and v.blocked is False, v and v.message
    assert "Fable as sole reviewer" in v.message
    rows = [json.loads(x) for x in (tmp_path / g.SOLE_LEDGER).read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["kind"] == "chain" and rows[0]["tip"] == m2
    assert rows[0]["paths"] == ["tools/career_scanner/scanner.py", "tools/report_extra.py"]


def test_a_sole_cleared_chain_preview_records_nothing(tmp_path, monkeypatch):
    base, m2 = _sole_chain(tmp_path, monkeypatch)
    v = g.check_chain(tmp_path, base, m2)
    assert v is not None and v.blocked is False and "Fable as sole reviewer" in v.message
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_a_chain_with_outside_reviews_records_nothing_even_at_push(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    git, base, t1, t2, m1, m2, tr = _two_branch_chain(tmp_path)
    _row(tmp_path, tree=tr[t1], paths=["tools/career_scanner/scanner.py"])
    _row(tmp_path, tree=tr[t2], paths=["tools/report_extra.py"])
    v = g.check_chain(tmp_path, base, m2, record=True)
    assert v is not None and v.blocked is False and "sole reviewer" not in v.message
    assert not (tmp_path / g.SOLE_LEDGER).exists()


def test_the_sole_ledger_root_falls_back_when_main_cannot_be_placed(tmp_path, monkeypatch):
    def boom(_root):
        raise RuntimeError("cannot place")
    monkeypatch.setattr(g, "main_checkout_of", boom)
    assert g.sole_ledger_root(tmp_path) == Path(tmp_path)


def test_families_cover_in_the_sole_window_without_a_record_list(monkeypatch):
    """A caller that passes no sole_used list still gets the verdict, and nothing raises."""
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    assert g.families_cover({g.AUTHOR_FAMILY}, 2, [], "x") is True

