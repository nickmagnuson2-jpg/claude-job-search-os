"""The producer/consumer path contract for the career-scan role queue.

WHY THIS FILE EXISTS
--------------------
From 2026-08-11 to 2026-09-02 the career scanner ran daily and scored roughly thirty
roles a night. Nobody ever saw one. The scanner wrote `data/inbox.md`; `/standup`'s
"Career-scan matches" section globbed the `inbox/` DIRECTORY for `*career-scan*` files
that had never existed and never could. Producer healthy, consumer pointing elsewhere,
no error anywhere, for three weeks.

That defect is invisible to unit tests: both halves work perfectly in isolation. It is
only detectable by asserting the two halves refer to the SAME path, which is what this
file does.
"""
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools.career_scanner.scanner import role_queue_path  # noqa: E402
from tools.role_queue_read import read_queue  # noqa: E402

STANDUP_SKILL = REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md"


def test_the_reader_reads_the_path_the_writer_writes(tmp_path):
    """The core contract, exercised rather than asserted about."""
    import json
    from tools.career_scanner.scanner import write_role_queue

    role = {"company": "Acme", "title": "Deployment Strategist",
            "url": "https://boards.example/1", "score": 7, "published_at": "2026-09-01"}
    written = write_role_queue(tmp_path, [role], [], [])
    assert written == role_queue_path(tmp_path)

    out = read_queue(tmp_path)
    assert out["exists"] is True, "the reader could not find what the writer just wrote"
    assert out["new_count"] == 1
    assert out["roles"][0]["title"] == "Deployment Strategist"


def test_standup_invokes_the_reader_by_name():
    """The skill must actually call the tool.

    Without this, the reader can be correct and still be orphaned - which is precisely
    the shape of the original bug. A path contract that both halves satisfy is useless
    if the surface never calls either.
    """
    if not STANDUP_SKILL.is_file():
        pytest.skip("standup SKILL.md not present")
    text = STANDUP_SKILL.read_text(encoding="utf-8")
    assert "role_queue_read.py" in text, (
        "/standup does not invoke tools/role_queue_read.py, so scanned roles reach "
        "nobody. This is the 2026-09-02 defect restated."
    )


def test_standup_surfaces_the_fit_overlay_warning():
    """115.F3: role_queue_read emits fit_overlay_warning when the scan ran without the
    revealed-fit overlay. /standup renders only the fields its rules name, so a warning
    the skill does not name reaches nobody, which is the defect restated."""
    if not STANDUP_SKILL.is_file():
        pytest.skip("standup SKILL.md not present")
    text = STANDUP_SKILL.read_text(encoding="utf-8")
    # Inside the Drift step, which renders whatever new_count is. The new-roles block
    # renders only on a non-zero night, so naming the field there left a quiet night plus
    # an unusable spec looking like a clean scan (Grok r1 1893.F2).
    start = text.index("**Drift (from `results.role_queue.data.target_drift`)")
    end = text.index("Empty queue with `new_count: 0`", start)
    drift_step = text[start:end]
    assert "`results.role_queue.data.fit_overlay_warning`, when non-null, is one item" in drift_step, (
        "/standup's Drift step does not render fit_overlay_warning, so an unusable "
        "fit-spec is silent on a quiet night")
    assert "fit overlay warning\nincluded" in text[end:end + 400]


def test_standup_no_longer_globs_the_directory_that_never_had_career_scan_files():
    """The dead branch must be gone, not merely supplemented.

    A category that can never match trains the reader to ignore the section it lives
    in, which is how ~30 roles a day went unnoticed.
    """
    if not STANDUP_SKILL.is_file():
        pytest.skip("standup SKILL.md not present")
    text = STANDUP_SKILL.read_text(encoding="utf-8")
    # Look for the CATEGORISATION RULE, not any mention of the string. The skill now
    # documents the historical defect in prose, and a test that cannot tell an
    # explanation from a live rule would force the explanation to be deleted -- losing
    # the only record of why the section exists. Match the rule shape: a glob on the
    # same line as a routing arrow or the word "category".
    dead = [
        line for line in text.splitlines()
        if re.search(r"\*career-(scan|match)\*", line)
        and re.search(r"→|->|\bcategory\b", line)
    ]
    assert not dead, (
        "standup still categorises inbox/ files by a career-scan glob; no such file "
        f"has ever existed there and the scanner does not write them: {dead}"
    )


def test_a_missing_queue_is_reported_not_raised(tmp_path):
    """/standup must degrade, never fail, on a scan that has not run."""
    out = read_queue(tmp_path / "empty")
    assert out["exists"] is False
    assert out["new_count"] is None, "a missing queue must not report zero new roles"


def test_a_missing_queue_never_reports_zero(tmp_path):
    """Null and zero are different claims. 'The scan found nothing' and 'the scan did
    not run' must not render identically - that conflation is the false-zero defect
    one layer up."""
    out = read_queue(tmp_path / "nope")
    # Compared through a name: `is not 0` written literally makes the compiler emit a
    # SyntaxWarning on every parse, which filled the stderr tail of banked mutation rows.
    zero = 0
    assert out["new_count"] is not zero  # identity check is the point


# ---------------------------------------------------------------------------
# P0: a scan must never erase roles the reader has not acknowledged.
#
# Found by cross-model verification 2026-09-02, and it was LIVE when found: two test
# scans in a row had marked 22 roles seen while replacing the queue's new[] with an
# empty list. Those roles -- including three 7/10 in-lane Deployment Strategist reqs --
# were permanently invisible to /standup. The seen-set tracked "written once", not
# "surfaced to a human", which is the same silent-loss class the drain was built to end.
#
# Fail-safe direction is deliberate: an unacknowledged role re-surfaces (mild noise),
# never disappears (data loss).
# ---------------------------------------------------------------------------

def _r(url, title="Deployment Strategist", score=7):
    return {"company": "Acme", "title": title, "url": url, "score": score,
            "published_at": "2026-09-01"}


def test_a_second_scan_does_not_erase_unread_roles(tmp_path):
    """The live 2026-09-02 loss, as a regression."""
    from tools.career_scanner.scanner import write_role_queue, read_pending
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    # Second scan finds nothing new; the reader never ran in between.
    write_role_queue(tmp_path, [], [], [])
    pending = read_pending(tmp_path)
    assert len(pending) == 1, (
        "an unread role was erased by the next scan; this is the original silent-loss "
        "bug rebuilt inside its own fix"
    )


def test_pending_accumulates_across_scans(tmp_path):
    from tools.career_scanner.scanner import write_role_queue, read_pending
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    write_role_queue(tmp_path, [_r("https://b/2", title="Engagement Manager")], [], [])
    assert len(read_pending(tmp_path)) == 2


def test_pending_does_not_duplicate_the_same_role(tmp_path):
    from tools.career_scanner.scanner import write_role_queue, read_pending
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert len(read_pending(tmp_path)) == 1


def test_acknowledgement_clears_pending(tmp_path):
    """Only an explicit ack removes a role -- consumption, not production."""
    from tools.career_scanner.scanner import write_role_queue, read_pending
    from tools.role_queue_read import acknowledge
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert len(read_pending(tmp_path)) == 1
    acknowledge(tmp_path)
    assert read_pending(tmp_path) == []


def test_a_failed_render_leaves_roles_pending(tmp_path):
    """Reading without acknowledging must NOT consume. If /standup dies mid-render the
    roles must still be there next morning."""
    from tools.career_scanner.scanner import write_role_queue, read_pending
    from tools.role_queue_read import read_queue
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    read_queue(tmp_path)          # read, no ack
    assert len(read_pending(tmp_path)) == 1


# ---------------------------------------------------------------------------
# Orchestration-level tests. Everything above calls write_role_queue/read_queue
# DIRECTLY, so all of it survives deleting write_role_queue from scan_all_targets
# entirely -- named by the 2026-09-02 cross-model review as a surviving mutation.
# These drive the real pipeline function.
# ---------------------------------------------------------------------------

def _run_scan(tmp_path, monkeypatch, roles, targets=None):
    """Run scan_all_targets with the network and the scorer stubbed out."""
    from tools.career_scanner import scanner as sc
    monkeypatch.setattr(sc, "load_targets",
                        lambda root: targets if targets is not None
                        else [{"name": "Acme", "ats": "ashby", "slug": "acme"}])
    monkeypatch.setattr(sc, "fetch_company_roles",
                        lambda target, errors=None, cuts=None: [dict(r) for r in roles])
    monkeypatch.setattr(sc.time, "sleep", lambda *_: None)
    import tools.career_scanner.scorer as scorer
    monkeypatch.setattr(scorer, "load_scoring_context", lambda root, today=None: {"goals_stale": False})
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 7)
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda root: [])
    return sc.scan_all_targets(tmp_path)


def test_two_scans_before_any_read_lose_nothing(tmp_path, monkeypatch):
    """THE 2026-09-02 LIVE LOSS, driven through the real pipeline.

    Scan A finds a role and stamps it seen. Scan B finds the same role, now standing,
    and used to replace new[] with []. Twenty-two roles vanished this way.
    """
    from tools.career_scanner.scanner import read_pending
    r = _r("https://b/1")
    _run_scan(tmp_path, monkeypatch, [r])
    assert len(read_pending(tmp_path)) == 1
    _run_scan(tmp_path, monkeypatch, [r])          # nothing new; reader never ran
    assert len(read_pending(tmp_path)) == 1, "a scan erased an unread role"


def test_the_pipeline_writes_the_queue_before_marking_seen(tmp_path, monkeypatch):
    """If the queue write fails, nothing may be recorded as seen.

    Order is load-bearing: seen-but-never-queued is permanent invisibility, while
    queued-but-not-seen merely re-surfaces. This pins the direction.
    """
    from tools.career_scanner import scanner as sc
    from tools.career_scanner.dedup import load_seen

    def explode(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(sc, "_write_role_queue_locked", explode)
    with pytest.raises(OSError):
        _run_scan(tmp_path, monkeypatch, [_r("https://b/1")])
    assert load_seen(tmp_path) == {}, (
        "a role was marked seen although the queue write failed; it can never be "
        "surfaced again")


def test_a_scan_with_no_targets_is_a_failure_not_a_clean_zero(tmp_path, monkeypatch):
    from tools.role_queue_read import read_queue
    summary = _run_scan(tmp_path, monkeypatch, [], targets=[])
    assert summary["fetch_failures"] == 1
    out = read_queue(tmp_path)
    assert out["exists"] is True and out["fetch_failures"] == 1, (
        "a scan that examined nothing rendered as a scan that found nothing")


def test_acknowledging_by_key_leaves_the_rest_pending(tmp_path):
    """/standup renders the top N. Acking must not consume the tail it never showed."""
    from tools.career_scanner.scanner import write_role_queue, read_pending
    from tools.role_queue_read import read_queue, acknowledge
    write_role_queue(tmp_path, [_r("https://b/1"), _r("https://b/2"),
                                _r("https://b/3")], [], [])
    out = read_queue(tmp_path, top=2)
    assert len(out["ack_keys"]) == 2
    acknowledge(tmp_path, out["ack_keys"])
    left = read_pending(tmp_path)
    assert len(left) == 1 and left[0]["url"] == "https://b/3"


def test_acknowledging_a_missing_queue_does_not_raise(tmp_path):
    from tools.role_queue_read import acknowledge
    assert acknowledge(tmp_path / "nothing")["acknowledged"] == 0


def test_a_corrupt_queue_is_quarantined_not_overwritten(tmp_path):
    """The pending log is the only record that a role was found and not yet seen.

    Silently replacing a corrupt one destroys the evidence of what was lost.
    """
    from tools.career_scanner.scanner import write_role_queue, role_queue_path
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"new": [truncated', encoding="utf-8")
    write_role_queue(tmp_path, [_r("https://b/9")], [], [])
    assert path.with_suffix(path.suffix + ".corrupt").is_file(), (
        "a corrupt queue was overwritten; the record of what was lost is gone")


def test_a_wrong_shaped_queue_does_not_crash_the_reader(tmp_path):
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"new": "not a list"}', encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["roles"] == []


def test_pending_overflow_is_reported(tmp_path):
    """An unread log this long means the consumer is dead. Nothing is dropped -- the
    overflow is surfaced so a dead reader is visible instead of silent."""
    from tools.career_scanner.scanner import write_role_queue, PENDING_WARN_AT
    from tools.role_queue_read import read_queue
    write_role_queue(tmp_path, [_r(f"https://b/{i}")
                                for i in range(PENDING_WARN_AT + 1)], [], [])
    out = read_queue(tmp_path)
    assert out["pending_overflow"] is True
    assert out["new_count"] == PENDING_WARN_AT + 1, "roles were dropped at the cap"


# ---------------------------------------------------------------------------
# Written against SURVIVING MUTANTS, not against the code. Each test below was
# added because `tools/mutation_check.py tools/role_queue_read.py` showed the
# behaviour could be broken with the suite still green (2026-09-02).
# ---------------------------------------------------------------------------

def test_a_missing_queue_says_why(tmp_path):
    """`exists: false` with no reason is unactionable -- /standup cannot tell the
    reader whether the scan is broken or merely absent."""
    from tools.role_queue_read import read_queue
    out = read_queue(tmp_path / "gone")
    assert "scan" in out["reason"].lower()


def test_an_unreadable_queue_reports_rather_than_raises(tmp_path):
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["exists"] is False
    assert "unreadable" in out["reason"] and out["new_count"] is None


def test_a_non_iterable_new_field_does_not_crash_the_reader(tmp_path):
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"scanned_at": "2026-09-02T00:00:00+00:00", "fetch_failures": 0,'
                    ' "new": 5}', encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["roles"] == [] and out["new_count"] == 0


def test_roles_are_ordered_by_score_then_recency(tmp_path):
    """Nick's stated ordering, 2026-09-02: fit first, recency as the tiebreaker.
    Sorting by date alone floated a 3/10 SEO role above every in-lane role."""
    from tools.career_scanner.scanner import write_role_queue
    from tools.role_queue_read import read_queue
    write_role_queue(tmp_path, [
        dict(_r("https://b/low", title="SEO Strategist", score=3),
             published_at="2026-09-02"),
        dict(_r("https://b/old", score=7), published_at="2026-08-01"),
        dict(_r("https://b/new", score=7), published_at="2026-09-01"),
    ], [], [])
    got = [r["url"] for r in read_queue(tmp_path)["roles"]]
    assert got == ["https://b/new", "https://b/old", "https://b/low"]


def _write_queue_at(tmp_path, scanned_at):
    import json
    from tools.career_scanner.scanner import role_queue_path
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scanned_at": scanned_at, "new": [], "new_count": 0,
                                "fetch_failures": 0}), encoding="utf-8")


def test_a_stale_queue_is_reported_stale(tmp_path):
    """A daily job silent for 36h is broken, not quiet. Without this the reader
    renders three-day-old postings as today's news."""
    from datetime import datetime, timedelta, timezone
    from tools.role_queue_read import read_queue, STALE_AFTER_HOURS
    old = datetime.now(timezone.utc) - timedelta(hours=STALE_AFTER_HOURS + 5)
    _write_queue_at(tmp_path, old.isoformat(timespec="seconds"))
    out = read_queue(tmp_path)
    assert out["is_stale"] is True and out["stale_hours"] > STALE_AFTER_HOURS


def test_a_fresh_queue_is_not_reported_stale(tmp_path):
    from datetime import datetime, timezone
    from tools.role_queue_read import read_queue
    _write_queue_at(tmp_path, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    assert read_queue(tmp_path)["is_stale"] is False


def test_a_naive_timestamp_is_read_as_utc_not_crashed_on(tmp_path):
    """The writer emits tz-aware, but a hand-edited or older queue may not."""
    from datetime import datetime, timezone
    from tools.role_queue_read import read_queue
    naive = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    _write_queue_at(tmp_path, naive)
    out = read_queue(tmp_path)
    assert out["stale_hours"] is not None and abs(out["stale_hours"]) < 1


def test_acknowledging_a_missing_queue_creates_nothing(tmp_path):
    """An ack must not conjure an empty queue -- that would turn "the scan never ran"
    into "the scan found nothing", the false zero one layer up."""
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import acknowledge
    out = acknowledge(tmp_path)
    assert out["acknowledged"] == 0 and out["remaining"] == 0
    assert "reason" in out
    assert not role_queue_path(tmp_path).is_file()


def test_acknowledge_reports_what_it_consumed(tmp_path):
    from tools.career_scanner.scanner import write_role_queue
    from tools.role_queue_read import acknowledge
    write_role_queue(tmp_path, [_r("https://b/1"), _r("https://b/2")], [], [])
    out = acknowledge(tmp_path, ["https://b/1"])
    assert out == {"acknowledged": 1, "remaining": 1}


def test_the_cli_reads_and_acks(tmp_path):
    """The skill invokes the CLI, not the function. Nothing above executes main()."""
    import json
    import subprocess
    from tools.career_scanner.scanner import write_role_queue, read_pending
    write_role_queue(tmp_path, [_r("https://b/1"), _r("https://b/2")], [], [])
    cli = [sys.executable, str(REPO_ROOT / "tools" / "role_queue_read.py"),
           "--repo-root", str(tmp_path)]
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"}
    read = subprocess.run(cli + ["--top", "1"], capture_output=True, text=True, env=env)
    assert read.returncode == 0, read.stderr
    payload = json.loads(read.stdout)
    assert payload["new_count"] == 2 and len(payload["ack_keys"]) == 1

    ack = subprocess.run(cli + ["--ack", payload["ack_keys"][0]],
                         capture_output=True, text=True, env=env)
    assert ack.returncode == 0, ack.stderr
    assert json.loads(ack.stdout)["acknowledged"] == 1
    assert len(read_pending(tmp_path)) == 1


def test_the_standup_skill_acknowledges_after_rendering():
    """Rendering without acking makes the queue grow forever; acking without
    rendering loses roles. The skill must do both, in that order."""
    if not STANDUP_SKILL.is_file():
        pytest.skip("standup SKILL.md not present")
    text = STANDUP_SKILL.read_text(encoding="utf-8")
    assert "--ack" in text, "/standup never acknowledges; the pending log only grows"
    assert text.index("--top 5") < text.index("--ack"), (
        "/standup acks before it renders; a crash mid-render would consume the roles")


# ---------------------------------------------------------------------------
# Scanner-side mutants. Same method as the block above: each of these was a
# surviving mutation in `tools/mutation_check.py tools/career_scanner/scanner.py`.
# ---------------------------------------------------------------------------

def test_a_dry_run_writes_no_queue(tmp_path, monkeypatch):
    """--dry-run must not consume or mutate state. Without this, previewing a scan
    silently marks roles seen and enqueues them."""
    from tools.career_scanner import scanner as sc
    from tools.career_scanner.dedup import load_seen
    monkeypatch.setattr(sc, "load_targets",
                        lambda root: [{"name": "Acme", "ats": "ashby", "slug": "a"}])
    monkeypatch.setattr(sc, "fetch_company_roles",
                        lambda t, errors=None, cuts=None: [dict(_r("https://b/1"))])
    monkeypatch.setattr(sc.time, "sleep", lambda *_: None)
    import tools.career_scanner.scorer as scorer
    monkeypatch.setattr(scorer, "load_scoring_context", lambda root, today=None: {"goals_stale": False})
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 7)
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda root: [])
    sc.scan_all_targets(tmp_path, dry_run=True)
    assert not sc.role_queue_path(tmp_path).is_file()
    assert load_seen(tmp_path) == {}


def test_a_dry_run_with_no_targets_writes_no_queue(tmp_path, monkeypatch):
    from tools.career_scanner import scanner as sc
    monkeypatch.setattr(sc, "load_targets", lambda root: [])
    summary = sc.scan_all_targets(tmp_path, dry_run=True)
    assert summary["fetch_failures"] == 1
    assert not sc.role_queue_path(tmp_path).is_file()


def test_the_scan_returns_a_summary_of_what_it_did(tmp_path, monkeypatch):
    summary = _run_scan(tmp_path, monkeypatch, [_r("https://b/1"), _r("https://b/2")])
    assert summary["total_fetched"] == 2
    assert summary["new_since_last_scan"] == 2
    assert summary["companies_scanned"] == 1
    assert summary["fetch_failures"] == 0


def test_an_acknowledged_role_does_not_come_back(tmp_path, monkeypatch):
    """The seen-set is what makes acknowledgement final. Without it a role would
    re-enter pending on every scan forever -- the daily-repeat defect returning."""
    from tools.career_scanner.scanner import read_pending
    from tools.role_queue_read import acknowledge
    r = _r("https://b/1")
    _run_scan(tmp_path, monkeypatch, [r])
    acknowledge(tmp_path)
    _run_scan(tmp_path, monkeypatch, [r])
    assert read_pending(tmp_path) == [], "an acknowledged role was re-surfaced"


def test_the_scan_ranks_by_score(tmp_path, monkeypatch):
    from tools.career_scanner import scanner as sc
    scores = {"https://b/low": 2, "https://b/high": 9}
    import tools.career_scanner.scorer as scorer
    monkeypatch.setattr(sc, "load_targets",
                        lambda root: [{"name": "Acme", "ats": "ashby", "slug": "a"}])
    monkeypatch.setattr(sc, "fetch_company_roles", lambda t, errors=None, cuts=None: [
        dict(_r("https://b/low")), dict(_r("https://b/high"))])
    monkeypatch.setattr(sc.time, "sleep", lambda *_: None)
    monkeypatch.setattr(scorer, "load_scoring_context", lambda root, today=None: {"goals_stale": False})
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: scores[role["url"]])
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda root: [])
    summary = sc.scan_all_targets(tmp_path)
    assert [r["url"] for r in summary["roles"]] == ["https://b/high", "https://b/low"]


def test_the_same_role_twice_in_one_scan_is_enqueued_once(tmp_path):
    from tools.career_scanner.scanner import write_role_queue, read_pending
    write_role_queue(tmp_path, [_r("https://b/1"), _r("https://b/1")], [], [])
    assert len(read_pending(tmp_path)) == 1


def test_a_queue_that_is_valid_json_but_not_an_object_is_quarantined(tmp_path):
    """`[]` parses fine and then breaks every consumer. Treat it as corruption."""
    from tools.career_scanner.scanner import (
        write_role_queue, role_queue_path, read_pending)
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]", encoding="utf-8")
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert path.with_suffix(path.suffix + ".corrupt").is_file()
    assert len(read_pending(tmp_path)) == 1


def test_corruption_is_announced_on_stderr(tmp_path, capsys):
    from tools.career_scanner.scanner import write_role_queue, role_queue_path
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{oops", encoding="utf-8")
    write_role_queue(tmp_path, [], [], [])
    assert "CORRUPT" in capsys.readouterr().err


def test_a_failed_queue_write_leaves_no_temp_file(tmp_path, monkeypatch):
    """A nightly job that leaks a .tmp per failure fills the directory silently."""
    import tools.career_scanner.scanner as sc
    monkeypatch.setattr(sc.json, "dump", lambda *a, **k: (_ for _ in ()).throw(
        ValueError("unserialisable")))
    with pytest.raises(ValueError):
        sc.write_queue_payload(tmp_path, {"new": []})
    assert list((tmp_path / "tools").glob("*.tmp")) == []


def test_a_parser_caught_failure_without_an_error_list_does_not_crash(tmp_path,
                                                                     monkeypatch):
    """`errors=None` is the documented default and the scan must survive it."""
    import tools.career_scanner.ashby as mod
    from tools.career_scanner.scanner import fetch_company_roles

    def dead(slug, errors=None):
        if errors is not None:
            errors.append({"reason": "HTTP 404"})
        return []

    monkeypatch.setattr(mod, "fetch_ashby_detailed", dead)
    assert fetch_company_roles(
        {"name": "Acme", "ats": "ashby", "slug": "a"}) == []


def test_a_missing_queue_is_not_announced_as_corruption(tmp_path, capsys):
    """"Not there yet" and "damaged" are different claims. Conflating them on a fresh
    machine would print CORRUPT on the very first run."""
    from tools.career_scanner.scanner import read_pending
    assert read_pending(tmp_path) == []
    assert "CORRUPT" not in capsys.readouterr().err


def test_the_scan_logs_its_per_company_progress(tmp_path, monkeypatch, capsys):
    """The launchd log is the only trace of a nightly run. A scan that says nothing
    per company cannot be diagnosed after the fact -- which is how 24 of 45 configured
    companies were skipped unnoticed for three weeks."""
    from tools.career_scanner import scanner as sc
    hits = {"Acme": [dict(_r("https://b/1"))], "Empty Co": []}
    monkeypatch.setattr(sc, "load_targets", lambda root: [
        {"name": "Acme", "ats": "ashby", "slug": "a"},
        {"name": "Empty Co", "ats": "ashby", "slug": "e"}])
    monkeypatch.setattr(sc, "fetch_company_roles",
                        lambda t, errors=None, cuts=None: hits[t["name"]])
    monkeypatch.setattr(sc.time, "sleep", lambda *_: None)
    import tools.career_scanner.scorer as scorer
    monkeypatch.setattr(scorer, "load_scoring_context", lambda root, today=None: {"goals_stale": False})
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 7)
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda root: [])
    sc.scan_all_targets(tmp_path, dry_run=True)
    err = capsys.readouterr().err
    assert "Scanning Acme (ashby)" in err and "Scanning Empty Co (ashby)" in err
    assert "Found 1 matching roles" in err
    assert "No roles found" in err


def test_the_scan_rate_limits_between_companies_but_not_after_the_last(tmp_path,
                                                                      monkeypatch):
    """0.5s between boards (T-02-09). Sleeping after the LAST company adds dead time
    to every nightly run; not sleeping at all hammers the ATS endpoints."""
    from tools.career_scanner import scanner as sc
    calls = []
    monkeypatch.setattr(sc, "load_targets", lambda root: [
        {"name": f"Co{i}", "ats": "ashby", "slug": str(i)} for i in range(3)])
    monkeypatch.setattr(sc, "fetch_company_roles", lambda t, errors=None, cuts=None: [])
    monkeypatch.setattr(sc.time, "sleep", lambda s: calls.append(s))
    import tools.career_scanner.scorer as scorer
    monkeypatch.setattr(scorer, "load_scoring_context", lambda root, today=None: {"goals_stale": False})
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 0)
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda root: [])
    sc.scan_all_targets(tmp_path, dry_run=True)
    assert calls == [0.5, 0.5], f"3 companies must sleep twice, got {calls}"


# --- second-round findings (cross-model re-verification, 2026-09-02) -----------

def test_an_empty_object_queue_is_not_a_clean_zero(tmp_path):
    """`{}` is valid JSON that carries no verdict. Reading it as "0 new, 0 failures"
    is the false zero one layer above the parsers."""
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["exists"] is False and out["new_count"] is None


@pytest.mark.parametrize("body", ["[]", '"a string"', "5", "null"])
def test_a_non_object_queue_does_not_crash_the_reader(tmp_path, body):
    """Each of these parses fine and then raises AttributeError on .get()."""
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["exists"] is False and out["new_count"] is None


def test_a_lying_new_count_is_ignored_in_favour_of_the_list(tmp_path):
    """A stored count that disagrees with the list would render "3 new roles" above
    an empty list, or nothing above three."""
    import json
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scanned_at": "2026-09-02T00:00:00+00:00",
                                "fetch_failures": 0, "new_count": 99,
                                "new": [_r("https://b/1")]}), encoding="utf-8")
    assert read_queue(tmp_path)["new_count"] == 1


def test_a_partial_ack_does_not_switch_off_a_live_overflow_warning(tmp_path):
    from tools.career_scanner.scanner import write_role_queue, PENDING_WARN_AT
    from tools.role_queue_read import read_queue, acknowledge
    write_role_queue(tmp_path, [_r(f"https://b/{i}")
                                for i in range(PENDING_WARN_AT + 5)], [], [])
    acknowledge(tmp_path, ["https://b/0"])
    out = read_queue(tmp_path)
    assert out["new_count"] == PENDING_WARN_AT + 4
    assert out["pending_overflow"] is True, (
        "the overflow warning was cleared while the overflow was still true")


def test_a_full_ack_clears_the_overflow_warning(tmp_path):
    from tools.career_scanner.scanner import write_role_queue, PENDING_WARN_AT
    from tools.role_queue_read import read_queue, acknowledge
    write_role_queue(tmp_path, [_r(f"https://b/{i}")
                                for i in range(PENDING_WARN_AT + 5)], [], [])
    acknowledge(tmp_path)
    assert read_queue(tmp_path)["pending_overflow"] is False


def test_the_scan_survives_an_unusable_lock_directory(tmp_path, monkeypatch):
    """The lock sidecar lives outside the repo, so it can be unwritable in a sandbox,
    a container, or a read-only home. Losing the whole nightly run to that would be a
    far worse failure than the two-simultaneous-scans race the lock prevents."""
    from tools.career_scanner import scanner as sc
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "nope" / "denied"))
    monkeypatch.setattr(sc.inbox_lock, "file_lock",
                        lambda *a, **k: (_ for _ in ()).throw(
                            PermissionError("read-only file system")))
    write_role_queue = sc.write_role_queue
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert len(sc.read_pending(tmp_path)) == 1


def test_a_failed_write_inside_the_lock_still_propagates(tmp_path, monkeypatch):
    """The fail-open lock must fail open on ITS OWN failure, never swallow the body's.

    An earlier version wrapped the yield in the same try, so a failed queue write was
    swallowed -- and a swallowed queue write is exactly what lets save_seen run and
    mark roles seen that were never queued. That is the P0 this whole change exists to
    close, reintroduced by its own guard.
    """
    from tools.career_scanner import scanner as sc
    monkeypatch.setattr(sc, "write_queue_payload",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        sc.write_role_queue(tmp_path, [_r("https://b/1")], [], [])


@pytest.mark.parametrize("stamp", [None, "", 12345, []])
def test_an_unusable_timestamp_is_not_read_as_fresh(tmp_path, stamp):
    """`null` crashed fromisoformat outright; `""` read as never-stale, so a queue
    frozen for months rendered as this morning's news."""
    import json
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scanned_at": stamp, "fetch_failures": 0, "new": []}),
                    encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["exists"] is False and out["new_count"] is None


def test_a_queue_missing_only_its_failure_count_is_not_trusted(tmp_path):
    """fetch_failures is the field that distinguishes "examined nothing" from "found
    nothing". A queue without it cannot make either claim."""
    import json
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scanned_at": "2026-09-02T00:00:00+00:00", "new": []}),
                    encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["exists"] is False and "fetch_failures" in out["reason"]


def test_a_malformed_timestamp_is_not_read_as_fresh(tmp_path):
    import json
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    path = role_queue_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scanned_at": "last Tuesday", "fetch_failures": 0,
                                "new": []}), encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["stale_hours"] is None and out["is_stale"] is False


def test_the_queue_write_actually_takes_the_lock(tmp_path, monkeypatch):
    """Without this, deleting the lock acquisition is invisible: every test here is
    sequential, so nothing else notices an unlocked writer."""
    import contextlib
    from tools.career_scanner import scanner as sc
    taken = []

    @contextlib.contextmanager
    def spy(path, timeout=None):
        taken.append(Path(path).name)
        yield path

    monkeypatch.setattr(sc.inbox_lock, "file_lock", spy)
    sc.write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert taken == [sc.role_queue_path(tmp_path).name]


def test_proceeding_without_the_lock_is_announced(tmp_path, monkeypatch, capsys):
    """Failing open silently would hide that the race protection is off."""
    from tools.career_scanner import scanner as sc
    monkeypatch.setattr(sc.inbox_lock, "file_lock",
                        lambda *a, **k: (_ for _ in ()).throw(
                            PermissionError("read-only file system")))
    sc.write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    assert "without the queue lock" in capsys.readouterr().err


def test_the_reader_does_not_emit_whole_job_descriptions(tmp_path):
    """The queue stores the full posting; /standup renders six fields. Emitting
    description_plain puts tens of kilobytes of prose into the morning briefing."""
    from tools.career_scanner.scanner import write_role_queue, read_pending
    from tools.role_queue_read import read_queue
    role = dict(_r("https://b/1"), description_plain="x" * 5000, department="Solutions")
    write_role_queue(tmp_path, [role], [], [])
    out = read_queue(tmp_path)
    assert "description_plain" not in out["roles"][0]
    # ...but the queue itself keeps everything, because /apply needs it.
    assert read_pending(tmp_path)[0]["description_plain"] == "x" * 5000


def test_the_reader_emits_what_standup_renders(tmp_path):
    from tools.career_scanner.scanner import write_role_queue
    from tools.role_queue_read import read_queue
    write_role_queue(tmp_path, [_r("https://b/1")], [], [])
    got = read_queue(tmp_path)["roles"][0]
    for field in ("title", "company", "url", "score", "published_at"):
        assert field in got, f"/standup renders {field} and the reader dropped it"


def test_the_closed_row_tag_survives_the_queue(tmp_path):
    """586.F2: the scanner tags a role that matches a closed pipeline row, and /standup reads
    roles through this queue, so the tag must survive the reader's field filter."""
    from tools.career_scanner.scanner import write_role_queue
    role = {"company": "Acme", "title": "Deployment Strategist", "url": "https://boards.example/2",
            "score": 7, "previously_closed": "Rejected, 2026-01-05"}
    write_role_queue(tmp_path, [role], [], [])
    assert read_queue(tmp_path)["roles"][0]["previously_closed"] == "Rejected, 2026-01-05"


def test_a_later_closed_row_tag_reaches_a_role_already_pending(tmp_path):
    """615.F1: a role queued untagged, then closed in the pipeline, comes back as standing
    with the tag. /standup reads only the pending log, so the tag must land there."""
    from tools.career_scanner.scanner import write_role_queue
    role = {"company": "Acme", "title": "Deployment Strategist", "url": "https://boards.example/3",
            "score": 7}
    other = dict(role, url="https://boards.example/4")
    write_role_queue(tmp_path, [role, other], [], [])
    assert "previously_closed" not in read_queue(tmp_path)["roles"][0]
    write_role_queue(tmp_path, [], [dict(role, previously_closed="Rejected, 2026-02-01"), other], [])
    by_url = {r["url"]: r for r in read_queue(tmp_path)["roles"]}
    assert len(by_url) == 2
    assert by_url[role["url"]]["previously_closed"] == "Rejected, 2026-02-01"
    # An untagged pending role stays untagged.
    assert "previously_closed" not in by_url[other["url"]]


def test_a_held_queue_lock_stops_the_write_instead_of_racing(tmp_path, monkeypatch):
    """647.F4/649.F3: a lock timeout means another scan holds the lock. Writing anyway
    is the race the lock exists to stop, so the scan fails and marks nothing seen; the
    roles re-surface on the next scan."""
    import contextlib
    from tools.career_scanner import scanner as sc
    from tools.career_scanner.dedup import load_seen

    @contextlib.contextmanager
    def held(*a, **k):
        raise sc.inbox_lock.LockTimeout("held by another scan")
        yield

    monkeypatch.setattr(sc.inbox_lock, "file_lock", held)
    with pytest.raises(sc.inbox_lock.LockTimeout):
        _run_scan(tmp_path, monkeypatch, [_r("https://b/1")])
    assert load_seen(tmp_path) == {}


def test_an_unwritable_lock_dir_still_fails_open(tmp_path, monkeypatch):
    """The documented fail-open stays for the case it was written for: no lock dir."""
    import contextlib
    from tools.career_scanner import scanner as sc
    from tools.role_queue_read import read_queue

    @contextlib.contextmanager
    def unwritable(*a, **k):
        raise OSError("read-only cache dir")
        yield

    monkeypatch.setattr(sc.inbox_lock, "file_lock", unwritable)
    _run_scan(tmp_path, monkeypatch, [_r("https://b/1")])
    assert read_queue(tmp_path)["exists"] is True


# ---------------------------------------------------------------- S3 kb-drift-1128
# Drift reaches the morning page on a zero-new night (overnight 11-28, outcome O2). The
# target-drift report rode the queue from 2026-11-06 and its only renderer was
# /scan-companies; /standup renders the queue only when new_count is non-zero, and the
# morning page had no drift block at all. This drives the real chain: scanner -> queue ->
# role_queue_read (the collector's own argv) -> morning_page.build_view -> render.

STALE_FACTS = {
    "drift": True, "today": "2026-11-27", "keys": ["role_title.acme"],
    "scopes": {
        "copies": {"files": 3, "hits": 1, "held": 0, "unreadable": 0,
                   "would_block_on_next_edit": 1,
                   "first_hits": [{"path": "data/company-notes/acme.md", "line": 4,
                                   "key": "role_title.acme", "kind": "superseded"}]},
        "artifacts": {"files": 9, "hits": 2, "held": 1, "unreadable": 0,
                      "would_block_on_next_edit": 2,
                      "first_hits": [{"path": "output/acme/112026-acme-prep.md", "line": 18,
                                      "key": "role_title.acme", "kind": "superseded"}]}}}


def _scan_with(tmp_path, monkeypatch, fact_report=None, fact_raises=None, target=None):
    import tools.facts as facts_mod
    import tools.target_drift as td

    def fake_nightly(root, today, records_file=None, short=False):
        if fact_raises is not None:
            raise fact_raises
        return dict(fact_report)
    monkeypatch.setattr(facts_mod, "nightly", fake_nightly)
    if target is not None:
        monkeypatch.setattr(td, "nightly", lambda root, today: dict(target))
    return _run_scan(tmp_path, monkeypatch, [])          # 0 roles: a new_count = 0 night


def _collect_role_queue(tmp_path):
    """The collector's own argv for the role queue, pointed at tmp_path."""
    import tools.standup_collect as sc_mod
    argv = list(sc_mod.commands("2026-11-27", read_only=True, root=tmp_path)["role_queue"])
    argv[0] = str(REPO_ROOT / argv[0])
    argv[argv.index("--repo-root") + 1] = str(tmp_path)
    return {"results": {"role_queue": sc_mod.run_one(argv, tmp_path, read_only=True)}}


def _page(collector):
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import morning_page as mp
    from datetime import datetime
    now = datetime(2026, 11, 27, 7, 0)
    return mp.render(mp.build_view({"collector": collector}, now), now, demo=True)


def _drift_section(page):
    m = re.search(r'<section id="drift"[^>]*>(.*?)</section>', page, re.S)
    assert m, "the morning page has no drift section"
    return re.sub(r"<[^>]+>", " ", m.group(1))


def test_fact_drift_reaches_the_morning_page_on_a_zero_new_night(tmp_path, monkeypatch):
    _scan_with(tmp_path, monkeypatch, fact_report=STALE_FACTS)
    col = _collect_role_queue(tmp_path)
    data = col["results"]["role_queue"]["data"]
    assert data["new_count"] == 0
    assert data["target_drift"]["fact_drift"]["drift"] is True, "fact_drift did not ride the queue"
    text = _drift_section(_page(col))
    assert "Stale facts: 3 lines" in text, text
    assert "output/acme/112026-acme-prep.md:18" in text, text


def test_fact_drift_alone_sets_the_top_level_drift_flag(tmp_path, monkeypatch):
    # A nested key does not set the flag the renderers read (synthesis S3).
    _scan_with(tmp_path, monkeypatch, fact_report=STALE_FACTS,
               target={"drift": False, "problems": [], "titles": []})
    td = _collect_role_queue(tmp_path)["results"]["role_queue"]["data"]["target_drift"]
    assert td["drift"] is True


def test_a_raising_fact_sweep_cannot_stop_the_queue(tmp_path, monkeypatch):
    # career-scan has 24 clean runs; the fact sweep must never be the thing that stops it
    # writing the queue (org 2f condition, 19:13). The error rides the queue as drift.
    _scan_with(tmp_path, monkeypatch, fact_raises=RuntimeError("sweep exploded"))
    data = _collect_role_queue(tmp_path)["results"]["role_queue"]["data"]
    assert data["exists"] is True
    fd = data["target_drift"]["fact_drift"]
    assert fd["drift"] is True and "sweep exploded" in fd["error"]
    assert "Fact sweep could not run" in _drift_section(_page(_collect_role_queue(tmp_path)))


def test_standup_renders_drift_outside_the_new_count_gate():
    if not STANDUP_SKILL.is_file():
        pytest.skip("standup SKILL.md not present")
    text = STANDUP_SKILL.read_text(encoding="utf-8")
    m = re.search(r"(\*\*Drift[^\n]*\*\*)(.*?)(?=\n\*\*|\n#)", text, re.S)
    assert m, "/standup has no drift step"
    heading, step = m.group(1), m.group(2)
    assert "target_drift" in step and "fact_drift" in step
    # The live rule, not a history sentence that happens to name new_count.
    assert "EVERY day" in heading and "whatever `new_count` is" in heading, (
        "the drift heading must carry the rule: render EVERY day, whatever new_count is")
    assert not re.search(r"only when `?new_count`? is non-zero", heading + step), (
        "the drift step must not instruct rendering only on a non-zero new_count")
    # No other rule in the skill may silence a new_count-0 queue without exempting drift.
    for para in re.split(r"\n\s*\n", text):
        flat = " ".join(para.split())
        if "new_count: 0" in flat and "nothing at all" in flat:
            assert "Drift" in flat, (
                "a 'new_count: 0 renders nothing at all' rule must exempt the Drift step: "
                + flat[:160])
    # The queue written before kb-drift-1128 (target_drift, no fact_drift) and the clean
    # night use drift_view's own strings, so /standup cannot read either as silence.
    assert "Fact sweep not in this queue" in step
    assert "No drift." in step


# ---------------------------------------------------------------------------
# The location policy in the nightly scan (owner ruling G2, 2026-11-28; repo-anonymize.md)
# ---------------------------------------------------------------------------

def test_scan_with_no_location_policy_says_so(tmp_path, monkeypatch, capsys):
    from tools.career_scanner import company_scorer as cs
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(tmp_path / "absent.yaml"))
    cs._CACHE.clear()
    summary = _run_scan(tmp_path, monkeypatch, [_r("https://b/9")])
    assert "no location filter set" in summary["location_filter"]
    assert "no location filter set" in capsys.readouterr().err


def test_scan_with_a_policy_names_it(tmp_path, monkeypatch, capsys):
    from tools.career_scanner import company_scorer as cs
    p = tmp_path / "location.yaml"
    p.write_text("home: {terms: [new york]}\n")
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(p))
    cs._CACHE.clear()
    summary = _run_scan(tmp_path, monkeypatch, [_r("https://b/10")])
    assert summary["location_filter"] == f"policy {p}"
    assert "NOTE:" not in capsys.readouterr().err   # the note is for a scan with no policy


def test_scan_with_a_malformed_policy_records_a_failure_and_still_writes_the_queue(tmp_path, monkeypatch):
    from tools.career_scanner import company_scorer as cs
    from tools.career_scanner.scanner import role_queue_path
    p = tmp_path / "location.yaml"
    p.write_text("home: {}\n")
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(p))
    cs._CACHE.clear()
    summary = _run_scan(tmp_path, monkeypatch, [_r("https://b/11")])
    assert summary["fetch_failures"] == 1 and summary["new_roles"] == 0
    assert "location.yaml" in summary["fetch_failure_detail"][0]["reason"]
    assert "location.yaml" in summary["location_filter"]
    assert role_queue_path(tmp_path).is_file()


def test_the_location_filter_reaches_the_queue(tmp_path, monkeypatch):
    """1745.F1/F2, 1752.F1, 1747.F3 (P0-C): /standup reads the queue, not stderr."""
    from tools.career_scanner import company_scorer as cs
    from tools.career_scanner.scanner import read_queue_payload
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(tmp_path / "absent.yaml"))
    cs._CACHE.clear()
    _run_scan(tmp_path, monkeypatch, [_r("https://b/12")])
    assert "no location filter set" in read_queue_payload(tmp_path)["location_filter"]


# ---------------------------------------------------------------- review round 2 (S2, 2026-11-28; org 1e ruling 14:05)

def test_read_queue_returns_the_location_filter(tmp_path, monkeypatch):
    """r2 1353 (P0 R2-B): /standup calls read_queue, which dropped the key."""
    from tools.career_scanner import company_scorer as cs
    monkeypatch.setenv(cs.LOCATION_CONFIG_ENV, str(tmp_path / "absent.yaml"))
    cs._CACHE.clear()
    _run_scan(tmp_path, monkeypatch, [_r("https://b/13")])
    assert "no location filter set" in (read_queue(tmp_path).get("location_filter") or "")


def test_the_nightly_scan_reads_the_policy_of_the_scanned_repo(tmp_path, monkeypatch):
    """r2 1353 G2 F2, G3 F6: a scan with --repo-root used this checkout's policy."""
    from tools.career_scanner import company_scorer as cs
    monkeypatch.delenv(cs.LOCATION_CONFIG_ENV, raising=False)
    cs._CACHE.clear()
    pol = tmp_path / "data" / "location.yaml"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text("home:\n  terms: [new york]\n")
    try:
        _run_scan(tmp_path, monkeypatch, [_r("https://b/14")])
        assert read_queue(tmp_path)["location_filter"] == f"policy {pol}"
    finally:
        cs._CACHE.clear()
