"""Suite for tools/scan_promotion_candidates.py, the detector behind the promotion loop.

WHY THIS ONE MATTERS. It is the only reader of `occurrences`/`promoted`/`reopen_gate`/
`last_cited`, and it decides which memory rules surface as promotion candidates. Every
failure mode it has is SILENT in the worst direction: a rule that stops being detected does
not error, it simply stops appearing, and the backlog reads as an all-clear. Two such
defects are already documented in the source and are pinned here as regressions:

  * 2026-08-13 -- `promoted: partial -- <what's missing>` counted as promoted. 41 files had
    been set to `partial` precisely so half-landed rules would NOT read as done; the
    detector dropped every one. Fixing it took candidates from 12 to 35.
  * 2026-08-25 -- `promoted: "no -- CORRECTED ..."` counted as promoted, because the check
    was an exact match against ("no","false","",0). Writing down WHY a rule was unpromoted
    was the act that hid it: 11 rules at >=2 fires silently left the backlog, three at 5.

Before this file the module had no suite of its own; its 47/125 came from unrelated tests.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import scan_promotion_candidates as spc  # noqa: E402


def fm(**kw) -> str:
    meta = "\n".join(f"  {k}: {v}" for k, v in kw.items())
    return f"---\nname: r\ndescription: d\nmetadata:\n{meta}\n---\n\nbody\n"


# --- parse_frontmatter ------------------------------------------------------

def test_no_frontmatter_yields_an_empty_dict():
    assert spc.parse_frontmatter("just a body\n") == {}


def test_frontmatter_must_start_at_the_top_of_the_file():
    assert spc.parse_frontmatter("preamble\n---\nname: r\n---\n") == {}


def test_metadata_keys_are_flattened_alongside_top_level_keys():
    got = spc.parse_frontmatter(fm(occurrences=3, promoted="no"))
    assert got["name"] == "r"
    assert got["occurrences"] == "3"
    assert got["promoted"] == "no"


def test_quoted_values_have_their_quotes_stripped():
    assert spc.parse_frontmatter(fm(reopen_gate='"3rd fire"'))["reopen_gate"] == "3rd fire"


def test_blank_and_non_key_lines_are_skipped():
    assert spc.parse_frontmatter("---\nname: r\n\n- a bullet\nvalue\n---\n")["name"] == "r"


def test_a_later_top_level_key_ends_the_metadata_block():
    parsed = spc.parse_frontmatter(
        "---\nmetadata:\n  occurrences: 2\ntop: yes\n---\n")
    assert parsed["occurrences"] == "2"
    assert parsed["top"] == "yes"


# --- _is_scannable ----------------------------------------------------------

@pytest.mark.parametrize("name", [
    "MEMORY.md", "MEMORY.backup.md", "archive-2026-05.md", "archived-x.md",
    "audit-2026-07-07.md", "promotion-backlog-2026-07.md", "index-tools.md",
])
def test_non_rule_files_are_not_scanned(name):
    assert spc._is_scannable(name) is False


@pytest.mark.parametrize("name", [
    "feedback_x.md", "reference_y.md", "project_z.md", "user_a.md",
])
def test_rule_files_are_scanned(name):
    assert spc._is_scannable(name) is True


def test_candidates_come_from_learning_state_records_not_the_name_filter(tmp_path):
    """Codex s1 r2 F1 / Grok s1 F1 (2026-11-25): the candidate population is
    learning_state.iter_records, so a record named like an archive is a candidate, a rollup
    is not, and a broken record is listed as a defect. iter_candidate_files keeps its name
    filter for the coverage and staleness signals only."""
    record = ('---\nname: a\ndescription: d\nmetadata:\n  occurrences: 2\n  promoted: "no"\n'
              '  reopen_at: 2\n---\nb\n')
    (tmp_path / "archive-live-rule.md").write_text(record, encoding="utf-8")
    (tmp_path / "archive-2026-05.md").write_text("# rollup\n  occurrences: 4\n", encoding="utf-8")
    (tmp_path / "feedback_broken.md").write_text(
        "---\nname: b\nmetadata:\n  occurrences: 3\n  promoted: [no\n---\n", encoding="utf-8")
    got = {c["file"]: c["gate_state"] for c in spc.candidates_of(tmp_path)}
    assert got == {"archive-live-rule.md": "due", "feedback_broken.md": "defect"}
    assert "archive-live-rule.md" not in {p.name for p, _ in spc.iter_candidate_files(tmp_path)}


# --- is_promoted: the two documented incidents ------------------------------

@pytest.mark.parametrize("value", [
    "partial", "partial -- hook still missing", "PARTIAL -- x",
])
def test_partial_is_not_promoted(value):
    """2026-08-13: counting partial as promoted hid the exact gap it was invented to show."""
    assert spc.is_promoted({"promoted": value}) is False


@pytest.mark.parametrize("value", [
    "no", "No", "false", "0", "",
    "no -- CORRECTED 2026-08-25, promotion claim refuted",
    "not promoted", "not yet -- blocked on the detector",
])
def test_an_annotated_no_still_reads_as_unpromoted(value):
    """2026-08-25: an exact match let `no -- <reason>` read as a promotion tier. Writing
    down WHY a rule was unpromoted was the act that removed it from the backlog."""
    assert spc.is_promoted({"promoted": value}) is False


def test_a_missing_promoted_key_defaults_to_unpromoted():
    assert spc.is_promoted({}) is False


@pytest.mark.parametrize("value", ["skill", "hook", "principle", "hard-rule",
                                   "yes -- hook, 2026-08-19"])
def test_a_real_tier_reads_as_promoted(value):
    assert spc.is_promoted({"promoted": value}) is True


@pytest.mark.parametrize("value", ["none", "notation"])
def test_word_boundary_keeps_lookalike_tiers_promoted(value):
    """`\\b` is load-bearing: without it, any tier starting with 'no' would be swallowed
    and the rule would sit in the backlog forever."""
    assert spc.is_promoted({"promoted": value}) is True


def test_partially_promoted_is_detected_separately():
    assert spc.is_partially_promoted({"promoted": "partial -- x"}) is True
    assert spc.is_partially_promoted({"promoted": "skill"}) is False


# --- is_terminal: fails open ------------------------------------------------

@pytest.mark.parametrize("value", ["true", "yes", "1", "TRUE"])
def test_an_explicit_mark_suppresses(value):
    assert spc.is_terminal({"terminal": value}) is True


@pytest.mark.parametrize("value", ["ture", "maybe", "", "no", "0"])
def test_anything_else_leaves_the_rule_a_candidate(value):
    """Fails OPEN on purpose: a typo must not silently suppress a rule forever."""
    assert spc.is_terminal({"terminal": value}) is False


def test_a_missing_terminal_key_leaves_the_rule_a_candidate():
    assert spc.is_terminal({}) is False


# --- coverage: the honest denominator ---------------------------------------

def _write(d: Path, name: str, body: str):
    (d / name).write_text(body, encoding="utf-8")


def test_coverage_denominator_counts_files_without_the_schema(tmp_path):
    """The whole point of iter_candidate_files: any ratio computed inside the filtered
    loop is 100% by construction, because the filter pre-selects its own numerator."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=2, promoted="no"))
    _write(tmp_path, "feedback_b.md", "---\nname: b\n---\n\nno schema\n")
    cov = spc.schema_coverage(tmp_path)
    assert cov["files"] == 2
    assert cov["visible"] == 1
    assert cov["invisible"] == 1
    assert cov["pct"] == 50.0


def test_coverage_splits_feedback_rules_from_everything_else(tmp_path):
    """A blended percentage hides that the promotion signal only applies to feedback."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=2))
    _write(tmp_path, "reference_b.md", "---\nname: b\n---\n\nfact\n")
    cov = spc.schema_coverage(tmp_path)
    assert cov["feedback_rules"] == 1
    assert cov["feedback_visible"] == 1
    assert cov["feedback_pct"] == 100.0
    assert cov["pct"] == 50.0, "corpus-wide coverage must not be reported as the feedback one"


def test_index_and_archive_files_are_outside_the_denominator(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=1))
    _write(tmp_path, "index-tools.md", "---\nname: i\n---\n")
    _write(tmp_path, "archive-2026-05.md", "---\nname: a\n---\n")
    assert spc.schema_coverage(tmp_path)["files"] == 1


def test_coverage_on_an_empty_directory_does_not_divide_by_zero(tmp_path):
    cov = spc.schema_coverage(tmp_path)
    assert cov["files"] == 0
    assert cov["pct"] == 0.0
    assert cov["feedback_pct"] == 0.0


def test_load_memory_files_drops_files_without_occurrences(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=2))
    _write(tmp_path, "feedback_b.md", "---\nname: b\n---\n")
    assert [p.name for p, _ in spc.load_memory_files(tmp_path)] == ["feedback_a.md"]


# --- frozen shards and size budgets -----------------------------------------

def test_a_frozen_shard_is_recognised(tmp_path):
    p = tmp_path / "index-tools.md"
    p.write_text("# shard\n\n> FROZEN 2026-08-25. ARCHIVED, NOT MAINTAINED.\n", encoding="utf-8")
    assert spc.is_frozen_shard(p) is True


def test_an_ordinary_shard_is_not_frozen(tmp_path):
    p = tmp_path / "index-tools.md"
    p.write_text("# shard\n\nlive content\n", encoding="utf-8")
    assert spc.is_frozen_shard(p) is False


def test_a_frozen_shard_is_excluded_from_the_size_budget(tmp_path):
    """Frozen shards load nowhere, so their bytes are not a per-session tax; counting
    them buries the one file whose size still costs something every session."""
    big = "x" * (spc.SHARD_LIMIT_BYTES + 100)
    (tmp_path / "index-frozen.md").write_text(
        "> FROZEN 2026-08-25\n" + big, encoding="utf-8")
    (tmp_path / "index-live.md").write_text(big, encoding="utf-8")
    names = [d["file"] for d in spc.oversized_context_files(tmp_path, tmp_path)]
    assert "index-live.md" in names
    assert "index-frozen.md" not in names


def test_a_file_under_budget_is_not_reported(tmp_path):
    (tmp_path / "index-small.md").write_text("tiny", encoding="utf-8")
    assert spc.oversized_context_files(tmp_path, tmp_path) == []


def test_oversized_files_are_ranked_worst_first(tmp_path):
    (tmp_path / "index-a.md").write_text("x" * (spc.SHARD_LIMIT_BYTES + 10), encoding="utf-8")
    (tmp_path / "index-b.md").write_text("x" * (spc.SHARD_LIMIT_BYTES + 5000), encoding="utf-8")
    out = spc.oversized_context_files(tmp_path, tmp_path)
    assert [d["file"] for d in out] == ["index-b.md", "index-a.md"]
    assert out[0]["over_by"] > out[1]["over_by"]


def test_claude_md_gets_its_own_larger_budget(tmp_path):
    """A shard-sized CLAUDE.md is fine; using the shard limit for it would cry wolf."""
    (tmp_path / "CLAUDE.md").write_text(
        "x" * (spc.SHARD_LIMIT_BYTES + 100), encoding="utf-8")
    assert spc.oversized_context_files(tmp_path, tmp_path) == []
    (tmp_path / "CLAUDE.md").write_text(
        "x" * (spc.CLAUDE_MD_LIMIT_BYTES + 100), encoding="utf-8")
    assert [d["file"] for d in spc.oversized_context_files(tmp_path, tmp_path)] == ["CLAUDE.md"]


# --- the assertion that has to fail first -----------------------------------

def test_the_module_under_test_is_the_real_one():
    assert Path(spc.__file__).resolve() == (TOOLS / "scan_promotion_candidates.py").resolve()
    assert spc.SHARD_LIMIT_BYTES > 0 and spc.CLAUDE_MD_LIMIT_BYTES > spc.SHARD_LIMIT_BYTES


# --- parse_frontmatter: the block-header edge -------------------------------

def test_a_metadata_block_header_is_not_itself_a_key():
    """`metadata:` with no value opens the block; emitting it as a key would put an
    empty 'metadata' entry into every parsed rule."""
    parsed = spc.parse_frontmatter("---\nname: r\nmetadata:\n  occurrences: 2\n---\n")
    assert "metadata" not in parsed
    assert parsed["occurrences"] == "2"


def test_metadata_with_an_inline_value_is_kept_as_an_ordinary_key():
    parsed = spc.parse_frontmatter("---\nmetadata: inline-value\n---\n")
    assert parsed["metadata"] == "inline-value"


def test_with_last_cited_is_counted_independently_of_the_schema(tmp_path):
    """`last_cited` drives demotion and applies to every rule type, so its count must
    not be folded into the promotion-signal coverage number."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=2, last_cited="2026-01-01"))
    _write(tmp_path, "feedback_b.md", fm(occurrences=2))
    cov = spc.schema_coverage(tmp_path)
    assert cov["with_last_cited"] == 1
    assert cov["visible"] == 2


def test_an_undecodable_file_is_not_fatal_and_counts_as_a_rule_the_scan_cannot_see(tmp_path):
    """One corrupt byte sequence must not take down the whole scan. It also must not
    leave the denominator (review 309): it is a rule file, and it was not read."""
    _write(tmp_path, "feedback_ok.md", fm(occurrences=2))
    (tmp_path / "feedback_bad.md").write_bytes(b"\xff\xfe\x00binary")
    cov = spc.schema_coverage(tmp_path)
    assert (cov["files"], cov["visible"], cov["feedback_rules"], cov["feedback_visible"]) == (
        2, 1, 2, 1)


# --- main: the end-to-end signals -------------------------------------------

import json as _json           # noqa: E402
import subprocess as _sp       # noqa: E402
from datetime import date, timedelta  # noqa: E402

TOOL = TOOLS / "scan_promotion_candidates.py"


def _scan(memory_dir: Path, *extra) -> dict:
    # --min-coverage 0: these fixtures are small, deliberately partial corpora. The floor
    # is tested in test_scan_promotion_coverage.py.
    r = _sp.run([sys.executable, str(TOOL), "--memory-dir", str(memory_dir),
                 "--min-coverage", "0", *extra],
                capture_output=True, text=True, cwd=str(REPO_ROOT),
                env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return _json.loads(r.stdout)


def test_a_recurring_unpromoted_rule_is_a_candidate(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=2, promoted="no"))
    out = _scan(tmp_path)
    assert out["promotion_count"] == 1
    assert out["promotion_candidates"][0]["file"] == "feedback_a.md"


def test_a_single_fire_is_not_yet_a_candidate(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, promoted="no"))
    assert _scan(tmp_path)["promotion_count"] == 0


def test_a_promoted_rule_is_not_a_candidate(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=5, promoted="skill"))
    # Grok 2635.F1: the setting is passed. Contract off, a promoted rule is no candidate.
    assert spc.candidates_of(tmp_path, contract=False) == []
    # Contract on: a skill close that names no skill_file is refused, so it is a candidate
    # carrying the contract's reasons.
    (c,) = spc.candidates_of(tmp_path, contract=True)
    assert c["file"] == "feedback_a.md" and c["description"].startswith("contract: ")


def test_a_partial_rule_is_a_candidate_and_is_flagged_as_partial(tmp_path):
    """Surfaced in the same list because the remaining gap is real work, flagged so the
    backlog can distinguish finishing a half-built one from starting a new one."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=3, promoted="partial -- hook missing"))
    out = _scan(tmp_path)
    assert out["promotion_count"] == 1
    assert out["promotion_candidates"][0]["partial"] is True


def test_a_terminal_rule_is_excluded_from_promotion_but_still_reported(tmp_path):
    """Suppression is never silent: a filtered row that vanishes is indistinguishable
    from one the scanner lost."""
    _write(tmp_path, "feedback_a.md",
           fm(occurrences=4, promoted="no", terminal="true", terminal_reason="behavioral"))
    out = _scan(tmp_path)
    assert out["promotion_count"] == 0
    assert out["terminal_count"] == 1
    assert out["terminal_rules"][0]["terminal_reason"] == "behavioral"


def test_non_numeric_occurrences_is_treated_as_zero_not_a_crash(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences="many", promoted="no"))
    assert _scan(tmp_path)["promotion_count"] == 0


def test_a_stale_last_cited_is_a_demotion_candidate(tmp_path):
    old = (date.today() - timedelta(days=90)).isoformat()
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, last_cited=old))
    out = _scan(tmp_path)
    assert out["demotion_count"] == 1
    assert out["demotion_candidates"][0]["age_days"] >= 90


def test_a_recent_last_cited_is_not_a_demotion_candidate(tmp_path):
    recent = (date.today() - timedelta(days=3)).isoformat()
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, last_cited=recent))
    assert _scan(tmp_path)["demotion_count"] == 0


def test_the_stale_threshold_is_honoured(tmp_path):
    d = (date.today() - timedelta(days=30)).isoformat()
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, last_cited=d))
    assert _scan(tmp_path, "--stale-days", "60")["demotion_count"] == 0
    assert _scan(tmp_path, "--stale-days", "10")["demotion_count"] == 1


def test_a_malformed_date_is_skipped_rather_than_guessed(tmp_path):
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, last_cited="not-a-date"))
    out = _scan(tmp_path)
    assert out["demotion_count"] == 0
    assert out["status"] == "ok"


def test_a_rule_never_cited_gets_its_own_bucket(tmp_path):
    """Visible to promotion, invisible to demotion -- reported rather than silently
    skipped, because 'never cited since backfill' is itself demotion evidence."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=2, promoted="no"))
    out = _scan(tmp_path)
    assert out["never_cited_count"] == 1
    assert out["demotion_count"] == 0


def test_the_never_cited_sample_is_bounded(tmp_path):
    """~383 files right after backfill; dumping all of them buries the live signals."""
    for i in range(15):
        _write(tmp_path, f"feedback_{i}.md", fm(occurrences=1))
    out = _scan(tmp_path)
    assert out["never_cited_count"] == 15
    assert len(out["never_cited_sample"]) == 10


def test_needs_review_is_counted(tmp_path):
    """A backfilled `1` means 'unknown', not 'fired once'."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=1, needs_review="true"))
    assert _scan(tmp_path)["needs_review_count"] == 1


def test_coverage_travels_with_the_candidate_list(tmp_path):
    """An empty candidate list is only interpretable next to coverage: on 2026-08-13 a
    1-candidate result against 3.5% coverage read as an all-clear and was an empty scan."""
    _write(tmp_path, "feedback_a.md", fm(occurrences=2, promoted="no"))
    _write(tmp_path, "feedback_b.md", "---\nname: b\n---\n")
    out = _scan(tmp_path)
    assert out["schema_coverage"]["pct"] == 50.0
    assert out["schema_coverage"]["invisible"] == 1


def test_an_empty_memory_dir_reports_ok_with_zero_counts(tmp_path):
    out = _scan(tmp_path)
    assert out["status"] == "ok"
    assert out["promotion_count"] == 0 and out["demotion_count"] == 0


# --- cron mode: the unattended half ------------------------------------------
#
# The weekly memory-promotion-scan job ran this path until 2026-12-27; it now runs only by
# hand. It both WRITES a living doc and CREATES a todo. Everything above drives interactive mode, which
# left 23 of 30 surviving mutants in main(). A silent break here means the backlog quietly
# stops regenerating while the JSON report still looks correct.

def _cron(memory_dir: Path, repo_root: Path, *extra) -> dict:
    r = _sp.run([sys.executable, str(TOOL), "--memory-dir", str(memory_dir),
                 "--repo-root", str(repo_root), "--mode", "cron", "--min-coverage", "0",
                 *extra],
                capture_output=True, text=True, cwd=str(REPO_ROOT),
                env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return _json.loads(r.stdout)


def test_cron_mode_writes_the_backlog_doc(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no",
                                    reopen_gate="3rd fire"))
    out = _cron(mem, tmp_path)
    backlog = mem / "promotion-backlog.md"
    assert backlog.exists()
    assert out["backlog_written"] == str(backlog)
    body = backlog.read_text(encoding="utf-8")
    assert "feedback_a.md" in body
    assert "(3x)" in body
    assert "gate: 3rd fire" in body


def test_the_backlog_says_none_rather_than_going_blank(tmp_path):
    """An empty section and a missing section read the same to a skimmer; only one of
    them means 'the scan ran and found nothing'."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=1, promoted="no"))
    _cron(mem, tmp_path)
    body = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "_none_" in body
    assert "## Due for promotion" in body and "## Not due yet" in body
    assert "## Gate needs a number" in body
    assert "## Demotion candidates" in body


def test_the_backlog_carries_signal_health_next_to_the_candidates(tmp_path):
    """The 2026-08-13 lesson, in the doc a human actually reads: a short candidate list
    against low coverage is an empty scan, not an all-clear."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=2, promoted="no"))
    _write(mem, "feedback_b.md", "---\nname: b\n---\n")
    _cron(mem, tmp_path)
    body = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "Schema coverage" in body
    assert "Never cited" in body
    assert "Needs review" in body
    assert "UNKNOWN, not once" in body, "a backfilled 1 must not read as 'fired once'"


def test_the_demotion_heading_states_the_threshold_actually_used(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=1))
    _cron(mem, tmp_path, "--stale-days", "45")
    assert "unread >= 45d" in (mem / "promotion-backlog.md").read_text(encoding="utf-8")


def test_a_demotion_candidate_is_listed_with_its_age(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    old = (date.today() - timedelta(days=90)).isoformat()
    _write(mem, "feedback_a.md", fm(occurrences=1, last_cited=old))
    _cron(mem, tmp_path)
    body = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert f"last cited {old}" in body
    assert "d ago" in body


def test_dry_run_computes_without_writing(tmp_path):
    """The flag exists so the job can be exercised without mutating the memory tree."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no"))
    out = _cron(mem, tmp_path, "--dry-run")
    assert out["backlog_written"] is None
    assert not (mem / "promotion-backlog.md").exists()
    assert out["promotion_count"] == 1, "dry-run must still compute the real answer"


def test_cron_mode_creates_a_todo_when_candidates_exist(tmp_path):
    """The backlog doc is passive; the todo is the only part that reaches Nick. If this
    stops firing, the scan runs weekly forever and nothing surfaces."""
    mem = tmp_path / "memory"; mem.mkdir()
    (tmp_path / "tools").mkdir()
    marker = tmp_path / "todo-called.txt"
    (tmp_path / "tools" / "todo_write.py").write_text(
        "import sys, pathlib\n"
        f"pathlib.Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]), encoding='utf-8')\n",
        encoding="utf-8")
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no"))
    _cron(mem, tmp_path)
    assert marker.exists(), "todo_write.py was never invoked"
    args = marker.read_text(encoding="utf-8")
    assert "add" in args and "Low" in args
    assert "0 rules due for promotion + 1 with no reopen_at" in args


def test_no_todo_is_created_when_there_is_nothing_to_report(tmp_path):
    """A weekly todo that says 'nothing to do' is how a real one gets ignored."""
    mem = tmp_path / "memory"; mem.mkdir()
    (tmp_path / "tools").mkdir()
    marker = tmp_path / "todo-called.txt"
    (tmp_path / "tools" / "todo_write.py").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).write_text('x')\n", encoding="utf-8")
    _write(mem, "feedback_a.md", fm(occurrences=1, promoted="no"))
    _cron(mem, tmp_path)
    assert not marker.exists()


def test_dry_run_creates_no_todo_either(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    (tmp_path / "tools").mkdir()
    marker = tmp_path / "todo-called.txt"
    (tmp_path / "tools" / "todo_write.py").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).write_text('x')\n", encoding="utf-8")
    _write(mem, "feedback_a.md", fm(occurrences=5, promoted="no"))
    _cron(mem, tmp_path, "--dry-run")
    assert not marker.exists()


def test_a_missing_todo_script_does_not_break_the_run(tmp_path):
    """The job must survive a repo root where todo_write.py is absent, or one missing
    file takes down the whole weekly scan."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no"))
    out = _cron(mem, tmp_path)
    assert out["promotion_count"] == 1


def test_cron_mode_still_emits_the_full_json_report(tmp_path):
    """Both modes share one detection path; the report must not thin out in cron."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=2, promoted="no"))
    out = _cron(mem, tmp_path)
    for key in ("promotion_candidates", "demotion_candidates", "schema_coverage",
                "never_cited_count", "terminal_rules", "oversized_context_files"):
        assert key in out, key


# =====================================================================================
# RULE FAMILIES (added 2026-09-21)
#
# A defect shape written down 32 times under 32 names has 32 counters reading 1 or 2 and
# crosses no threshold, so every new instance reports as a first-timer. Summing by family
# is what makes it visible. These tests exist because every failure mode of that summation
# is silent in the same direction as the two regressions pinned at the top of this file:
# a member that stops being counted does not error, the total just quietly shrinks.
# =====================================================================================


def _fm(occ=None, promoted="no", terminal=None):
    fm = {"promoted": promoted}
    if occ is not None:
        fm["occurrences"] = occ
    if terminal is not None:
        fm["terminal"] = terminal
    return fm


def test_missing_registry_is_skipped_LOUDLY_not_silently():
    """No aggregation is fine. Being unable to tell that from 'no families' is not."""
    fams, reason = spc.load_rule_families(Path("/definitely/not/here.yaml"))
    assert fams == []
    assert reason, "a skipped registry must report WHY, or a silent skip reads as no families"
    assert "does not exist" in reason


def test_malformed_registry_reports_the_parse_failure(tmp_path):
    p = tmp_path / "rule-families.yaml"
    p.write_text("families: [unclosed\n", encoding="utf-8")
    fams, reason = spc.load_rule_families(p)
    assert fams == []
    assert "failed to parse" in reason


def test_registry_without_a_families_list_is_reported(tmp_path):
    p = tmp_path / "rule-families.yaml"
    p.write_text("schema_version: 1\n", encoding="utf-8")
    fams, reason = spc.load_rule_families(p)
    assert fams == []
    assert "no `families:` list" in reason


def test_real_registry_loads_and_declares_members():
    """The shipped file must actually parse -- a registry nobody can read counts nothing."""
    fams, reason = spc.load_rule_families(REPO_ROOT / "framework" / "rule-families.yaml")
    assert reason == ""
    assert fams, "framework/rule-families.yaml declares no families"
    for f in fams:
        assert f.get("canonical"), "every family needs a canonical name"
        assert f.get("members"), f"family {f.get('canonical')!r} declares zero members"


def test_family_sums_unpromoted_occurrences_across_members():
    fams = [{"canonical": "shape", "members": ["a", "b", "c"]}]
    by_stem = {"a": _fm(2), "b": _fm(3), "c": _fm(4)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["occurrences_total"] == 9
    assert row["occurrences_unpromoted"] == 9
    assert row["crosses_threshold"] is True


def test_promoted_members_count_toward_total_but_not_the_signal():
    """A landed rule is history, not backlog. Counting it would inflate the signal."""
    fams = [{"canonical": "shape", "members": ["a", "b"]}]
    by_stem = {"a": _fm(4, promoted="yes -- hook tier"), "b": _fm(3)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["occurrences_total"] == 7
    assert row["occurrences_unpromoted"] == 3
    assert row["promoted_members"] == 1
    assert row["crosses_threshold"] is False


def test_partial_promotion_still_counts_as_unpromoted():
    """Mirrors the 2026-08-13 regression: `partial` is half-landed, not done."""
    fams = [{"canonical": "shape", "members": ["a"]}]
    row = spc.family_candidates(fams, {"a": _fm(6, promoted="partial -- only sweeps")},
                                threshold=5)[0]
    assert row["occurrences_unpromoted"] == 6
    assert row["promoted_members"] == 0


def test_annotated_no_still_counts_as_unpromoted():
    """Mirrors the 2026-08-25 regression: writing down WHY must not hide the rule."""
    fams = [{"canonical": "shape", "members": ["a"]}]
    row = spc.family_candidates(fams, {"a": _fm(6, promoted="no -- CORRECTED, refuted")},
                                threshold=5)[0]
    assert row["occurrences_unpromoted"] == 6


def test_terminal_members_are_excluded_from_the_signal():
    fams = [{"canonical": "shape", "members": ["a", "b"]}]
    by_stem = {"a": _fm(9, terminal="true"), "b": _fm(1)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["terminal_members"] == 1
    assert row["occurrences_unpromoted"] == 1
    assert row["crosses_threshold"] is False


def test_stale_member_is_reported_not_silently_dropped():
    """A renamed or deleted rule shrinks a family's count. That must be visible."""
    fams = [{"canonical": "shape", "members": ["a", "gone"]}]
    row = spc.family_candidates(fams, {"a": _fm(2)}, threshold=5)[0]
    assert row["stale_members"] == ["gone"]
    assert row["occurrences_unpromoted"] == 2


def test_invisible_member_is_reported_separately_from_stale():
    """Present on disk but carrying no `occurrences` key: uncountable, and not the same
    defect as a missing file. Collapsing the two would hide a schema gap."""
    fams = [{"canonical": "shape", "members": ["a", "nokey"]}]
    by_stem = {"a": _fm(2), "nokey": _fm(None)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["invisible_members"] == ["nokey"]
    assert row["stale_members"] == []


def test_threshold_is_inclusive():
    fams = [{"canonical": "shape", "members": ["a"]}]
    assert spc.family_candidates(fams, {"a": _fm(5)}, threshold=5)[0]["crosses_threshold"] is True
    assert spc.family_candidates(fams, {"a": _fm(4)}, threshold=5)[0]["crosses_threshold"] is False


def test_family_with_zero_members_is_an_error_not_a_clean_zero():
    row = spc.family_candidates([{"canonical": "shape", "members": []}], {}, threshold=5)[0]
    assert "error" in row
    assert "ZERO members" in row["error"]
    assert "crosses_threshold" not in row


def test_family_with_no_canonical_name_is_an_error():
    row = spc.family_candidates([{"members": ["a"]}], {"a": _fm(9)}, threshold=5)[0]
    assert "error" in row and "canonical" in row["error"]


def test_non_mapping_family_entry_is_an_error():
    row = spc.family_candidates(["just a string"], {}, threshold=5)[0]
    assert "error" in row and "not a mapping" in row["error"]


def test_unparseable_occurrences_are_surfaced_not_silently_zeroed():
    """REWRITTEN 2026-09-21 after adversarial review.

    The previous version asserted only that the total was 3, which was true whether the
    bad value was routed to a visible bucket OR silently folded in as zero -- so the test
    could not fail and entrenched the defect it was named for. An unreadable count is an
    UNKNOWN count; folding it in as zero reports a measurement nobody made, and it cannot
    be told apart from a genuine first fire.
    """
    fams = [{"canonical": "shape", "members": ["a", "b"]}]
    by_stem = {"a": _fm("many"), "b": _fm(3)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["occurrences_unpromoted"] == 3
    assert row["unparseable_members"], "a bad value must be visible, not absorbed"
    assert "many" in row["unparseable_members"][0]
    assert "a" not in row["invisible_members"], "unreadable is not the same defect as uncountable"


# --- second mutation round, 2026-09-21 ------------------------------------------------
# 4 survivors in the family code, 3 of them the same defect in my own tests: asserting on
# rows[0] while a dropped `continue` appends a SECOND row that rows[0] never sees. The
# error row stayed correct, so the assertion passed, and the fall-through was invisible.


def test_no_canonical_emits_exactly_one_row():
    rows = spc.family_candidates([{"members": ["a"]}], {"a": _fm(9)}, threshold=5)
    assert len(rows) == 1, "an error row must not also fall through into a counted row"
    assert "error" in rows[0]


def test_zero_members_emits_exactly_one_row():
    rows = spc.family_candidates([{"canonical": "shape", "members": []}], {}, threshold=5)
    assert len(rows) == 1
    assert "error" in rows[0]


def test_invisible_member_is_excluded_from_counting_entirely():
    """Not merely counted as zero.

    A member with no `occurrences` key must be skipped, not folded in as a 0-fire member:
    folding it in would let it contribute to promoted_members and misreport how much of
    the family has landed. Detected by giving the invisible member `promoted: yes` -- if
    it is counted at all, promoted_members becomes 1.
    """
    fams = [{"canonical": "shape", "members": ["a", "nokey"]}]
    by_stem = {"a": _fm(6), "nokey": _fm(None, promoted="yes -- hook tier")}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["invisible_members"] == ["nokey"]
    assert row["promoted_members"] == 0, "an uncountable member must not be counted as landed"
    assert row["occurrences_total"] == 6


def test_missing_pyyaml_is_reported_not_silently_empty(monkeypatch, tmp_path):
    """Without PyYAML there is no aggregation, and the caller must be able to tell."""
    import sys as _sys

    p = tmp_path / "rule-families.yaml"
    p.write_text("families: []\n", encoding="utf-8")
    monkeypatch.setitem(_sys.modules, "yaml", None)
    fams, reason = spc.load_rule_families(p)
    assert fams == []
    assert "PyYAML unavailable" in reason



# =====================================================================================
# REGRESSION: adversarial cross-model review, 2026-09-21.
# Each of these reproduces a defect a second model found in code I had already tested,
# mutation-tested and declared covered. They exist to fail if the fix is reverted.
# =====================================================================================


def test_negative_occurrences_cannot_cancel_a_real_count():
    """A negative value drove a family UNDER its threshold. There is no minus-one fire."""
    fams = [{"canonical": "shape", "members": ["a", "b"]}]
    by_stem = {"a": _fm(10), "b": _fm(-10)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["occurrences_unpromoted"] == 10, "a negative must not cancel a real count"
    assert row["crosses_threshold"] is True
    assert any("negative" in u for u in row["unparseable_members"])


def test_duplicate_members_cannot_fabricate_a_crossing():
    """members: [a, a] with a at 3 reported 6 and crossed a threshold of 5."""
    fams = [{"canonical": "shape", "members": ["a", "a"]}]
    row = spc.family_candidates(fams, {"a": _fm(3)}, threshold=5)[0]
    assert row["occurrences_total"] == 3, "a member declared twice is still one member"
    assert row["crosses_threshold"] is False
    assert row["duplicate_members"] == ["a"], "the duplicate must be surfaced, not absorbed"
    assert row["members"] == 1 and row["declared_members"] == 2


def test_crossing_family_reaches_the_cron_backlog(tmp_path):
    """THE P0, and the test must READ THE BACKLOG, not just check an exit code.

    The aggregation was computed into the JSON report while cron mode built the backlog
    and the todo trigger from the per-file lists only: a family could cross its threshold
    and nothing headless would ever say so. The measured dimension existed and the action
    surface behaved as though only the old one did.

    A first version of this test ran with --dry-run and asserted rc == 0, which passes
    whether or not the family ever reaches the file. Same defect, in the test for it.
    """
    mem = tmp_path / "memory"
    mem.mkdir()
    for name in ("feedback_alpha", "feedback_beta"):
        (mem / f"{name}.md").write_text(
            "---\n"
            f"name: {name}\n"
            "description: d\n"
            "metadata:\n"
            "  node_type: memory\n"
            "  type: feedback\n"
            "  occurrences: 4\n"
            '  promoted: "no"\n'
            "  last_cited: 2026-09-21\n"
            "---\n\nbody\n", encoding="utf-8")
    fam = tmp_path / "rule-families.yaml"
    fam.write_text(
        "schema_version: 1\n"
        "families:\n"
        "  - canonical: demo-family\n"
        "    members: [feedback_alpha, feedback_beta]\n", encoding="utf-8")

    try:
        spc.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path),
                  "--families", str(fam), "--mode", "cron", "--family-threshold", "5"])
    except SystemExit as e:
        assert e.code == 0

    backlog = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "Rule families" in backlog, "the backlog has no family section at all"
    assert "demo-family" in backlog, "a CROSSING family never reached the backlog"
    assert "8 unpromoted fires" in backlog, "the backlog must carry the summed count"
    # Neither member crosses on its own (4 each, threshold 2 for files) -- the point is
    # that the FAMILY total is what surfaces, and it is attributed to the family name.
    assert "across 2 members" in backlog


def test_registry_defects_reach_the_backlog_even_with_no_crossing(tmp_path):
    """A stale or duplicated member silently shrinks or inflates a count. If it only
    appears in JSON, the registry rots unobserved."""
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "feedback_alpha.md").write_text(
        "---\nname: feedback_alpha\ndescription: d\nmetadata:\n  node_type: memory\n"
        "  type: feedback\n  occurrences: 1\n  promoted: \"no\"\n"
        "  last_cited: 2026-09-21\n---\n\nbody\n", encoding="utf-8")
    fam = tmp_path / "rule-families.yaml"
    fam.write_text("schema_version: 1\nfamilies:\n  - canonical: demo-family\n"
                   "    members: [feedback_alpha, feedback_gone]\n", encoding="utf-8")
    try:
        spc.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path),
                  "--families", str(fam), "--mode", "cron", "--family-threshold", "99"])
    except SystemExit as e:
        assert e.code == 0
    backlog = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "Registry defects" in backlog
    assert "feedback_gone" in backlog
    assert "named but absent on disk" in backlog


def test_skipped_registry_says_so_in_the_backlog(tmp_path):
    """No aggregation is acceptable. A backlog that cannot say so is not."""
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "feedback_alpha.md").write_text(
        "---\nname: feedback_alpha\ndescription: d\nmetadata:\n  node_type: memory\n"
        "  type: feedback\n  occurrences: 3\n  promoted: \"no\"\n"
        "  last_cited: 2026-09-21\n---\n\nbody\n", encoding="utf-8")
    try:
        spc.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path),
                  "--families", str(tmp_path / "does-not-exist.yaml"),
                  "--mode", "cron"])
    except SystemExit as e:
        assert e.code == 0
    backlog = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "NO FAMILY AGGREGATION RAN" in backlog


# --- consumer-side coverage, from the second adversarial round ------------------------
# Both verifiers converged: the functions now tell the truth in three states and every
# CONSUMER collapsed it back to two. The fix is ONE derived field, so no consumer
# enumerates gap buckets and misses the next one added.


def test_gaps_is_derived_from_every_bucket():
    fams = [{"canonical": "s", "members": ["gone", "nokey", "bad", "dup", "dup"]}]
    by_stem = {"nokey": _fm(None), "bad": _fm("many"), "dup": _fm(1)}
    row = spc.family_candidates(fams, by_stem, threshold=5)[0]
    assert row["fully_covered"] is False
    blob = " ".join(row["gaps"])
    for expected in ("gone", "nokey", "bad", "dup"):
        assert expected in blob, f"{expected} missing from the single gaps field"


def test_a_clean_family_is_fully_covered():
    row = spc.family_candidates([{"canonical": "s", "members": ["a"]}], {"a": _fm(9)},
                                threshold=5)[0]
    assert row["fully_covered"] is True
    assert row["gaps"] == []


def test_error_rows_carry_the_coverage_field_too():
    """A consumer reading one field must not crash or read False-y on an error row."""
    for fam in ([{"members": ["a"]}], [{"canonical": "s", "members": []}], ["not a dict"]):
        row = spc.family_candidates(fam, {}, threshold=5)[0]
        assert row["fully_covered"] is False
        assert row["gaps"]


def test_invisible_only_family_reaches_the_backlog(tmp_path):
    """THE CONSUMER BUG. The cron predicate read four of five buckets, so a family whose
    only defect was uncountable members printed '_none crossing_' and made no todo."""
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "reference_nokey.md").write_text(
        "---\nname: reference_nokey\ndescription: d\nmetadata:\n"
        "  node_type: memory\n  type: reference\n---\n\nbody\n", encoding="utf-8")
    fam = tmp_path / "f.yaml"
    fam.write_text("schema_version: 1\nfamilies:\n  - canonical: uncountable-only\n"
                   "    members: [reference_nokey]\n", encoding="utf-8")
    try:
        spc.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path),
                  "--families", str(fam), "--mode", "cron"])
    except SystemExit as e:
        assert e.code == 0
    backlog = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "Registry defects" in backlog
    assert "uncountable-only" in backlog
    assert "reference_nokey" in backlog


def test_is_promoted_still_fails_open_on_an_unknown_token():
    """PINNED DELIBERATELY. Tier names are open-ended, so an unrecognised value is taken
    for a tier. Closing this in 2026-09-21 dropped every bare tier back into the backlog
    and broke five tests. The vocabulary is gated at the schema tier (promotion_schema
    I5), which SURFACES a stray for a human instead of reclassifying it on a guess."""
    assert spc.is_promoted({"promoted": "some-future-tier"}) is True
    assert spc.is_promoted({"promoted": "n/a -- reference"}) is True


def test_cron_backlog_carries_the_schema_violations_section(tmp_path):
    """The wiring. promotion_schema ran from NOTHING until 2026-09-21 -- no hook, no job,
    no skill -- so its 50 violations reached nobody. It is imported by the weekly scan so
    the invariants cannot drift from their definition and the output lands in the file
    this job already writes."""
    import subprocess, sys as _s
    mem = tmp_path / "memory"; mem.mkdir()
    (mem / "feedback_x.md").write_text(
        "---\nname: feedback_x\nmetadata:\n  occurrences: 3\n  promoted: n/a -- stray\n"
        "  reopen_gate: \"3rd fire\"\n  last_cited: 2026-09-01\n---\n\nbody\n",
        encoding="utf-8")
    out = subprocess.run(
        [_s.executable, str(Path(spc.__file__)), "--memory-dir", str(mem),
         "--repo-root", str(tmp_path), "--mode", "cron"],
        capture_output=True, text=True)
    backlog = mem / "promotion-backlog.md"
    assert backlog.exists(), out.stdout[-800:]
    text = backlog.read_text(encoding="utf-8")
    assert "## Schema violations" in text
    # The other side of the cap: under the limit there must be NO "...and N more" tail.
    # Without this the truncation branch can be forced always-on and both tests pass.
    assert "...and" not in text


def test_schema_violation_list_is_truncated_with_a_count(tmp_path):
    """The backlog must not swallow a 200-line violation dump, and the tail must say how
    many were hidden. Asserting only that the section exists lets the cap and its counter
    be removed together."""
    import subprocess, sys as _s
    mem = tmp_path / "memory"; mem.mkdir()
    for i in range(45):                      # each file trips I5 exactly once
        (mem / f"feedback_v{i}.md").write_text(
            f"---\nname: feedback_v{i}\nmetadata:\n  occurrences: 2\n"
            "  promoted: n/a -- stray\n  reopen_gate: \"3rd fire\"\n"
            "  last_cited: 2026-09-01\n---\n\nbody\n", encoding="utf-8")
    subprocess.run(
        [_s.executable, str(Path(spc.__file__)), "--memory-dir", str(mem),
         "--repo-root", str(tmp_path), "--mode", "cron"], capture_output=True, text=True)
    text = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "## Schema violations" in text
    assert "...and" in text and "more" in text, "the hidden count must be stated"
    assert text.count("  - feedback_v") == 40, "the cap must actually cap"


def test_schema_section_lists_I8_last_and_states_its_denominator(tmp_path):
    """I8 arrives two lines per unproven exit1 record, 150 on the live tier on 2026-11-06.
    Listed first it would fill the 40-line cap and hide every other invariant, and the
    exit1 proven count must reach the file Nick reads, not only the CLI."""
    import subprocess, sys as _s
    mem = tmp_path / "memory"; mem.mkdir()
    for i in range(25):                      # each file trips I8 twice
        (mem / f"feedback_e{i:02d}.md").write_text(
            f"---\nname: feedback_e{i:02d}\nmetadata:\n  occurrences: 2\n"
            "  promoted: yes\n  exit_path: exit1\n  promoted_date: 2026-11-01\n"
            "  reopen_gate: \"3rd fire\"\n  last_cited: 2026-09-01\n---\n\nbody\n",
            encoding="utf-8")
    (mem / "feedback_zz_stray.md").write_text(
        "---\nname: feedback_zz_stray\nmetadata:\n  occurrences: 2\n"
        "  promoted: n/a -- stray\n  reopen_gate: \"3rd fire\"\n"
        "  last_cited: 2026-09-01\n---\n\nbody\n", encoding="utf-8")
    subprocess.run(
        [_s.executable, str(Path(spc.__file__)), "--memory-dir", str(mem),
         "--repo-root", str(tmp_path), "--mode", "cron"], capture_output=True, text=True)
    text = (mem / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "- exit1 proven (I8): 0 of 25 completed" in text
    shown = [ln for ln in text.splitlines() if ln.startswith("  - feedback_")]
    assert shown[0].startswith("  - feedback_zz_stray.md: I6"), shown[:2]
    assert all(": I8 " in ln for ln in shown[1:])


def _fake_todo_write(tmp_path, open_tasks):
    """A todo_write.py stand-in: `list` answers with `open_tasks`, `add` is recorded."""
    (tmp_path / "tools").mkdir(exist_ok=True)
    added = tmp_path / "added.txt"
    entries = [{"section": "Active", "task": t, "status": "Pending"} for t in open_tasks]
    (tmp_path / "tools" / "todo_write.py").write_text(
        "import json, sys, pathlib\n"
        "if 'list' in sys.argv:\n"
        f"    print(json.dumps({{'status': 'ok', 'entries': {entries!r}}}))\n"
        "elif 'add' in sys.argv:\n"
        f"    p = pathlib.Path({str(added)!r})\n"
        "    p.write_text((p.read_text() if p.exists() else '') + 'add\\n')\n",
        encoding="utf-8")
    return added


def test_an_open_refresh_todo_is_not_added_again(tmp_path):
    """2026-10-25: one row per run grew to 2,009 rows. One open reminder is enough."""
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no"))
    added = _fake_todo_write(tmp_path, ["Memory refresh: 1 rules due -- run /memory-refresh"])
    _cron(mem, tmp_path)
    assert not added.exists()


def test_a_refresh_todo_is_added_when_none_is_open(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    _write(mem, "feedback_a.md", fm(occurrences=3, promoted="no"))
    added = _fake_todo_write(tmp_path, ["Call the bank", "Memory refreshments for the party"])
    _cron(mem, tmp_path)
    assert added.read_text() == "add\n"


# swarm-120726a S1, 2026-12-08 (and Codex 2636.F1): the scanner judges a pointer path, and runs
# the contract overlay, against the repo root it is given (--repo-root), not the checkout its
# code runs from. The pointer names a file that exists only under the given root.
ONLY_HERE = "framework/s1_only_in_tmp_root.md"


@pytest.mark.parametrize("contract", [False, True], ids=["reader-off", "reader-on"])
def test_candidates_judge_a_pointer_against_the_given_root(tmp_path, monkeypatch, contract):
    root, mem = tmp_path / "given-repo", tmp_path / "given-mem"
    (root / "framework").mkdir(parents=True)
    (root / ONLY_HERE).write_text("# here\n", encoding="utf-8")
    mem.mkdir()
    (mem / "feedback_superseded.md").write_text(
        "---\nname: feedback_superseded\ndescription: d\nmetadata:\n  occurrences: 3\n"
        f"  promoted: superseded by {ONLY_HERE}\n  reopen_at: 3\n---\nbody\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert spc.candidates_of(mem, contract=contract, repo_root=root) == []
    assert [c["file"] for c in spc.candidates_of(mem, contract=contract)] == [
        "feedback_superseded.md"]   # the checkout's root, where the file is absent


def test_main_passes_its_repo_root_to_the_candidates(tmp_path, monkeypatch):
    seen = {}

    def fake(memory_dir, *, contract=None, repo_root=None):
        seen["repo_root"] = repo_root
        return []
    monkeypatch.setattr(spc, "candidates_of", fake)
    (tmp_path / "mem").mkdir()
    try:
        spc.main(["--memory-dir", str(tmp_path / "mem"), "--repo-root", str(tmp_path),
                  "--mode", "interactive"])
    except SystemExit:
        pass
    assert seen["repo_root"] == tmp_path.resolve()


# --- returned problems: a lesson after a closed LESSON-FIX opens one new item (S11) ----------

WS_HEAD = """# Workstream: Demo

| Field | Value |
|---|---|
| **Status** | OPEN |

```json next
"""


def _returned_repo(tmp_path, lessons, by="commit " + "a" * 40):
    """A repo whose demo workstream has LESSON-FIX 2 closed on 2026-11-20, and these lessons."""
    import json
    import workstream_write as ww
    fix = {"date": "2026-11-10", "done_when": "tests/scripts/test_gate.py::test_it passes",
           "action": ww.lesson_fix_action(2, "tools/gate.py", ["feedback_a.md"], "a fix")}
    close = {"date": "2026-11-20", "closes": ww.item_id(fix), "by": by}
    ws = tmp_path / "data" / "workstreams" / "demo.md"
    ws.parent.mkdir(parents=True)
    ws.write_text(WS_HEAD + json.dumps([fix, close], indent=2) + "\n```\n", encoding="utf-8")
    f = tmp_path / "output" / "lessons-1121" / "lessons.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text("".join(json.dumps({"swarm": "1121", "session": "p-abc123", "kind": "mistake",
                                     "lesson": "the same problem again", **x}) + "\n"
                         for x in lessons), encoding="utf-8")
    (tmp_path / "memory").mkdir()
    return ws, ww.item_id(fix)


def _lesson(day, surface="tools/gate.py", **kw):
    return {"at": f"{day}T20:00:00+00:00", "surface": surface, **kw}


def _returned_cron(tmp_path, capsys, *extra):
    import json
    with pytest.raises(SystemExit):
        spc.main(["--memory-dir", str(tmp_path / "memory"), "--repo-root", str(tmp_path),
                  "--mode", "cron", *extra])
    return json.loads(capsys.readouterr().out)["returned_fixes"]


def _next(ws):
    import json
    return json.loads(ws.read_text(encoding="utf-8").split("```json next\n")[1].split("```")[0])


@pytest.fixture
def locks(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))


@pytest.mark.parametrize("lessons,opened,other", [
    ([_lesson("2026-11-22", rule="feedback_a.md")], 1, 0),
    ([_lesson("2026-11-22", new_rule="feedback_a.md")], 1, 0),
    ([_lesson("2026-11-22", rule="feedback_a.md"), _lesson("2026-11-23", rule="feedback_a.md")], 1, 0),
    ([_lesson("2026-11-18", rule="feedback_a.md")], 0, 0),       # dated before the close
    ([_lesson("2026-11-20", rule="feedback_a.md")], 0, 0),       # the day of the close
    ([_lesson("2026-11-22", rule="feedback_b.md")], 0, 1),       # same file, another rule
    ([_lesson("2026-11-22")], 0, 1),                             # same file, no rule
    ([_lesson("2026-11-22", surface="tools/other.py", rule="feedback_a.md")], 0, 0),
])
def test_returned_problem_opens_one_new_item(tmp_path, capsys, locks, lessons, opened, other):
    import workstream_write as ww
    ws, closed_id = _returned_repo(tmp_path, lessons)
    got = _returned_cron(tmp_path, capsys)
    assert (len(got["reopened"]), len(got["same_file_other_rule"]), got["errors"]) == (opened, other, [])
    items = _next(ws)
    assert len(items) == 2 + opened
    if opened:
        fix = ww.parse_lesson_fix(items[-1])
        assert fix == {"number": 2, "file": "tools/gate.py", "rules": ["feedback_a.md"],
                       "reopens": closed_id,
                       "test": f"tests/scripts/test_gate.py::test_lesson_fix_2_returned_{closed_id}"}
        assert "output/lessons-1121/lessons.jsonl:1 of 2026-11-22" in items[-1]["action"]
        assert "closed on 2026-11-20" in items[-1]["action"]
    after = ws.read_bytes()
    assert _returned_cron(tmp_path, capsys)["reopened"] == []        # a second run adds none
    assert ws.read_bytes() == after


def test_a_fix_dropped_by_a_ruling_is_not_reopened(tmp_path, capsys, locks):
    ws, _ = _returned_repo(tmp_path, [_lesson("2026-11-22", rule="feedback_a.md")], by="RULING Q7")
    before = ws.read_bytes()
    assert _returned_cron(tmp_path, capsys)["reopened"] == []
    assert ws.read_bytes() == before


def test_a_dry_run_reports_the_returned_problem_and_writes_nothing(tmp_path, capsys, locks):
    ws, closed_id = _returned_repo(tmp_path, [_lesson("2026-11-22", rule="feedback_a.md")])
    before = ws.read_bytes()
    (row,) = _returned_cron(tmp_path, capsys, "--dry-run")["reopened"]
    assert (row["closed_item"], row["written"]) == (closed_id, False)
    assert ws.read_bytes() == before


@pytest.mark.parametrize("broken", ["read_rows", "closed_lesson_fixes"])
def test_a_failure_in_the_returned_check_leaves_the_backlog_written(tmp_path, capsys, locks,
                                                                    monkeypatch, broken):
    import swarm_lessons_write as slw
    import workstream_write as ww
    _returned_repo(tmp_path, [_lesson("2026-11-22", rule="feedback_a.md")])

    def boom(*a, **k):
        raise RuntimeError("broken on purpose")
    monkeypatch.setattr(slw if broken == "read_rows" else ww, broken, boom)
    got = _returned_cron(tmp_path, capsys)
    assert got["reopened"] == [] and "broken on purpose" in got["errors"][0]
    assert (tmp_path / "memory" / "promotion-backlog.md").is_file()


def test_a_broken_lesson_row_or_workstream_does_not_hide_the_others(tmp_path, capsys, locks):
    ws, _ = _returned_repo(tmp_path, [{"at": "2026-13-45T00:00", "surface": "tools/gate.py"},
                                      _lesson("2026-11-22", rule="feedback_a.md")])
    (ws.parent / "a-bad.md").write_text(WS_HEAD + "LESSON-FIX not json\n```\n", encoding="utf-8")
    got = _returned_cron(tmp_path, capsys)
    assert len(got["reopened"]) == 1 and got["errors"][0].startswith("a-bad.md: WriteError")


def test_the_earliest_later_lesson_is_the_one_a_reopened_item_names(tmp_path, capsys, locks):
    import json
    ws, _ = _returned_repo(tmp_path, [_lesson("2026-11-25", rule="feedback_a.md")])
    f = tmp_path / "output" / "lessons-1122" / "lessons.jsonl"   # read second, dated first
    f.parent.mkdir()
    f.write_text(json.dumps({"swarm": "1122", "session": "p-abc123", "kind": "mistake",
                             "lesson": "the same problem again",
                             **_lesson("2026-11-22", rule="feedback_a.md")}) + "\n", encoding="utf-8")
    (row,) = _returned_cron(tmp_path, capsys)["reopened"]
    assert row["lesson"] == "output/lessons-1122/lessons.jsonl:1"
    assert "output/lessons-1122/lessons.jsonl:1 of 2026-11-22" in _next(ws)[-1]["action"]


def test_a_workstream_without_a_lesson_fix_is_skipped_not_reported_as_broken(tmp_path, capsys, locks):
    ws, _ = _returned_repo(tmp_path, [_lesson("2026-11-22", rule="feedback_a.md")])
    (ws.parent / "plain.md").write_text("# Workstream: Plain\n\nNo header table.\n", encoding="utf-8")
    got = _returned_cron(tmp_path, capsys)
    assert (len(got["reopened"]), got["errors"]) == (1, [])


@pytest.mark.parametrize("kind,detail,opened", [
    ("bump", "feedback_a.md", 1),
    ("new-rule", "feedback_a.md", 1),
    ("bump", "feedback_b.md", 0),
    ("drop", "feedback_a.md did not apply here", 0),
])
def test_a_rule_named_only_when_the_lesson_was_disposed_reopens_the_item(tmp_path, capsys, locks,
                                                                         kind, detail, opened):
    """Most bump and new-rule events sit on a lesson row that names no rule."""
    import json
    import learning_ledger as ll
    _returned_repo(tmp_path, [_lesson("2026-11-22")])
    f = tmp_path / "output" / "lessons-1121" / "lessons.jsonl"
    at = "2026-11-23T20:00:00+00:00"
    event = {"type": "dispose", "at": at, "swarm": "1121", "session": "p-abc123", "line": 1,
             "lesson_sha": ll.item_sha("the same problem again"),
             "disposition": ll.make_disposition(kind, detail, "p-abc123", at)}
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    got = _returned_cron(tmp_path, capsys)
    assert (len(got["reopened"]), len(got["same_file_other_rule"]), got["errors"]) == \
        (opened, 1 - opened, [])


def test_the_backlog_file_lists_what_the_returned_check_found(tmp_path, capsys, locks):
    ws, closed_id = _returned_repo(tmp_path, [_lesson("2026-11-22", rule="feedback_a.md"),
                                              _lesson("2026-11-23")])
    (ws.parent / "a-bad.md").write_text(WS_HEAD + "LESSON-FIX not json\n```\n", encoding="utf-8")
    _returned_cron(tmp_path, capsys)
    backlog = (tmp_path / "memory" / "promotion-backlog.md").read_text(encoding="utf-8")
    section = backlog.split("## Returned lesson fixes\n\n")[1].split("\n\n")[0].splitlines()
    ref = "output/lessons-1121/lessons.jsonl"
    assert section[:2] == [f"- reopened: {closed_id}, lesson {ref}:1",
                           f"- same file, other rule: {closed_id}, lesson {ref}:2"]
    assert section[2].startswith("- error: a-bad.md: WriteError") and len(section) == 3
    (ws.parent / "a-bad.md").unlink()
    (tmp_path / ref).write_text("", encoding="utf-8")
    _returned_cron(tmp_path, capsys)
    backlog = (tmp_path / "memory" / "promotion-backlog.md").read_text(encoding="utf-8")
    assert "## Returned lesson fixes\n\n_none_\n" in backlog
