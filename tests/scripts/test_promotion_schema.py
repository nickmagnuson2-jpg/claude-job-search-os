"""A promotion must leave a record, and exit 2 must cost a detector.

These tests exist to prove the guard can FAIL. The two that matter most are the
never-waived pair: a grandfathered file still cannot take exit 2 without a detector
signature (I3), and a dispositioned file still cannot carry a gate that names no
number (I4). If either could be waived, the escape hatch this module closes reopens.
"""
import ast
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import promotion_schema as ps  # noqa: E402


def write_rule(tmp_path: Path, name: str, **keys) -> Path:
    body = ["---", "name: " + name.removesuffix(".md"), "metadata:"]
    for k, v in keys.items():
        body.append(f"  {k}: {v}")
    body += ["---", "", "Rule body."]
    p = tmp_path / name
    p.write_text("\n".join(body), encoding="utf-8")
    return p


NUMERIC_GATE = '"3rd fire -> promote to a hook"'
NOOP_GATE = '"No structural gate set -- reopen on the next dated fire."'


# ---------------------------------------------------------------- I1 promoted_date

def test_promoted_without_a_date_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", exit_path="exit1",
               reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert not report["ok"]
    assert any("I1" in v and "promoted_date is missing" in v for v in report["violations"])


def test_a_malformed_promoted_date_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="Aug 25 2026",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I1" in v and "not YYYY-MM-DD" in v for v in report["violations"])


def test_partial_counts_as_a_promotion_and_needs_a_record(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="partial -- half landed",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I1" in v for v in report["violations"]), (
        "partial is a promotion event that happened on a date; if it is exempt, "
        "the half that landed is lost and gets re-derived from scratch later"
    )


def test_an_unpromoted_rule_needs_no_record(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    assert ps.scan(tmp_path, {})["ok"]


# ---------------------------------------------------------------- I2 exit_path

def test_promoted_without_an_exit_path_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25")
    report = ps.scan(tmp_path, {})
    assert any("I2" in v and "exit_path is missing" in v for v in report["violations"])


def test_an_unrecognised_exit_path_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit3", reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I2" in v and "exit3" in v for v in report["violations"])


# ---------------------------------------------------------------- I3 the detector price

def test_exit2_without_a_detector_signature_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit2", reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I3" in v for v in report["violations"])


def test_exit2_with_a_detector_signature_is_clean(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit2", detector_signature='"a ratio with no denominator"',
               reopen_gate=NUMERIC_GATE)
    assert ps.scan(tmp_path, {})["ok"]


def test_an_empty_detector_signature_does_not_satisfy_the_price(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit2", detector_signature='""', reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I3" in v for v in report["violations"])


def test_grandfathering_CANNOT_waive_the_exit2_detector(tmp_path):
    """The one that keeps the escape hatch shut."""
    write_rule(tmp_path, "feedback_a.md", promoted="yes", exit_path="exit2",
               reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {"feedback_a.md": "legacy promotion"})
    assert any("I3" in v for v in report["violations"]), (
        "if the allowlist can waive I3, exit 2 becomes free again and the whole "
        "mechanism collapses"
    )


# ---------------------------------------------------------------- I4 numeric gates

def test_a_dispositioned_rule_with_a_no_op_gate_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit1", reopen_gate=NOOP_GATE)
    report = ps.scan(tmp_path, {})
    assert any("I4" in v for v in report["violations"])


def test_grandfathering_CANNOT_waive_the_numeric_gate(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", exit_path="exit1",
               reopen_gate=NOOP_GATE)
    report = ps.scan(tmp_path, {"feedback_a.md": "legacy promotion"})
    assert any("I4" in v for v in report["violations"])


def test_an_undispositioned_rule_is_not_held_to_the_numeric_gate(tmp_path):
    """I4 governs promotions from now on; it does not retro-fail the untouched backlog."""
    write_rule(tmp_path, "feedback_a.md", promoted="no", reopen_gate=NOOP_GATE)
    assert ps.scan(tmp_path, {})["ok"]


@pytest.mark.parametrize("gate,expected", [
    ("3rd fire -> promote", True),
    ("2nd occurrence", True),
    ("1 more fire and it goes to a hook", True),
    ("reopen on the next dated fire", False),
    ("No structural gate set", False),
    ("", False),
])
def test_gate_names_a_number(gate, expected):
    assert ps.gate_names_a_number(gate) is expected


# ---------------------------------------------------------------- I5 allowlist discipline

def test_a_grandfather_entry_with_an_empty_reason_is_a_violation(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    report = ps.scan(tmp_path, {"feedback_a.md": "   "})
    assert any("I5" in v for v in report["violations"])


def test_grandfathering_waives_the_missing_record(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes")
    assert ps.scan(tmp_path, {"feedback_a.md": "promoted before the fields existed"})["ok"]


# ---------------------------------------------------------------- scan / parse / CLI

def test_an_empty_scan_is_an_error_not_a_clean_bill(tmp_path):
    with pytest.raises(ValueError):
        ps.scan(tmp_path, {})


def test_parse_frontmatter_reads_nested_and_quoted_values():
    fm = ps.parse_frontmatter(
        '---\nname: x\nmetadata:\n  promoted: "yes -- hook tier, 2026-08-25: wired"\n'
        '  exit_path: exit1\n---\nbody\n'
    )
    assert fm["exit_path"] == "exit1"
    assert fm["promoted"].startswith("yes")


def test_parse_frontmatter_returns_empty_without_a_block():
    assert ps.parse_frontmatter("no frontmatter here") == {}


@pytest.mark.parametrize("value,expected", [
    ("yes", True), ("yes -- hook", True), ("partial -- half", True),
    ("no", False), ("", False),
])
def test_is_promoted_value(value, expected):
    assert ps.is_promoted_value(value) is expected


def test_report_counts_dispositions_by_exit_path(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    write_rule(tmp_path, "feedback_b.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="terminal", reopen_gate=NUMERIC_GATE)
    report = ps.scan(tmp_path, {})
    assert report["by_exit_path"] == {"exit1": 1, "terminal": 1}
    assert report["promoted_with_date"] == 2


def test_main_blocks_with_exit_2_on_a_violation(tmp_path, capsys):
    write_rule(tmp_path, "feedback_a.md", promoted="yes")
    gf = tmp_path / "gf.json"
    gf.write_text("{}", encoding="utf-8")
    rc = ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf)])
    assert rc == 2, "an exit-0 warning is not a gate; Claude Code never surfaces hook stderr"
    assert "VIOLATION" in capsys.readouterr().out


def test_main_returns_0_when_clean(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    gf = tmp_path / "gf.json"
    gf.write_text("{}", encoding="utf-8")
    assert ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf)]) == 0


def test_main_rejects_a_missing_memory_dir(tmp_path):
    assert ps.main(["--memory-dir", str(tmp_path / "nope")]) == 1


def test_main_rejects_a_malformed_grandfather_file(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    gf = tmp_path / "gf.json"
    gf.write_text("[1,2,3]", encoding="utf-8")
    assert ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf)]) == 1


def test_json_output_is_parseable(tmp_path, capsys):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    gf = tmp_path / "gf.json"
    gf.write_text("{}", encoding="utf-8")
    ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf), "--json"])
    assert json.loads(capsys.readouterr().out)["ok"] is True


# ---------------------------------------------------------------- the live corpus

def test_the_live_grandfather_file_has_no_empty_reasons():
    gf = ps.load_grandfather(ps.DEFAULT_GRANDFATHER)
    assert gf, "the grandfather file should list the legacy promotions, not be empty"
    empty = [k for k, v in gf.items() if not str(v).strip()]
    assert not empty, f"allowlist entries without a written reason: {empty}"


# ---------------------------------------------------------------- parser edges
# Added after the first mutation run left 18 mutants alive, most of them inside
# parse_frontmatter and the scan counters: the parser was accepting whatever it was
# given and the counters were never checked against a MIXED corpus, so forcing any
# of their branches changed nothing a test could see.

def test_a_block_not_at_the_top_of_the_file_is_not_frontmatter(tmp_path):
    """Without the startswith guard this parses a mid-file --- fence as frontmatter."""
    assert ps.parse_frontmatter("prose first\n---\npromoted: yes\n---\n") == {}


def test_an_unterminated_frontmatter_block_yields_nothing():
    assert ps.parse_frontmatter("---\npromoted: yes\nnever closed") == {}


def test_comment_lines_do_not_become_keys():
    fm = ps.parse_frontmatter("---\n# promoted: yes\nexit_path: exit1\n---\n")
    assert "promoted" not in fm
    assert fm["exit_path"] == "exit1"


def test_a_non_key_value_line_is_skipped_without_crashing():
    """Kills the DROP_CONTINUE after `if not m`, which otherwise dereferences None."""
    fm = ps.parse_frontmatter("---\nexit_path: exit1\n  - a bare list item\nname: x\n---\n")
    assert fm["exit_path"] == "exit1"
    assert fm["name"] == "x"


def test_load_grandfather_returns_empty_when_the_file_is_absent(tmp_path):
    assert ps.load_grandfather(tmp_path / "absent.json") == {}


# ---------------------------------------------------------------- counters on a MIXED corpus

def test_counters_discriminate_promoted_from_unpromoted(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    write_rule(tmp_path, "feedback_b.md", promoted="no")
    write_rule(tmp_path, "feedback_c.md", promoted="no")
    report = ps.scan(tmp_path, {})
    assert report["scanned"] == 3
    assert report["promoted_total"] == 1, "an unpromoted rule must not count as a promotion"


def test_promoted_with_date_does_not_count_an_undated_promotion(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    write_rule(tmp_path, "feedback_b.md", promoted="yes")
    report = ps.scan(tmp_path, {"feedback_b.md": "legacy, no date recoverable"})
    assert report["promoted_total"] == 2
    assert report["promoted_with_date"] == 1, (
        "this counter IS the drain-rate instrument; if it counts undated promotions "
        "the metric reports progress that did not happen"
    )


def test_with_exit_path_does_not_count_an_undispositioned_rule(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="terminal", reopen_gate=NUMERIC_GATE)
    write_rule(tmp_path, "feedback_b.md", promoted="no")
    report = ps.scan(tmp_path, {})
    assert report["with_exit_path"] == 1
    assert report["by_exit_path"] == {"terminal": 1}


# ---------------------------------------------------------------- diagnostics must be real
# Second mutation round: the CLI's error messages were unasserted, so every diagnostic
# print could be deleted with the suite green. A checker that blocks without saying why
# is a checker nobody can act on.

def test_a_frontmatter_block_not_at_the_top_is_not_parsed_even_when_it_holds_keys():
    """Without the startswith guard, `promoted: yes` below prose is read as frontmatter."""
    assert ps.parse_frontmatter("abc\npromoted: yes\n---\nbody") == {}


def test_a_missing_memory_dir_says_so(tmp_path, capsys):
    rc = ps.main(["--memory-dir", str(tmp_path / "nope")])
    assert rc == 1
    assert "not a directory" in capsys.readouterr().err


def test_a_malformed_grandfather_file_reports_the_reason(tmp_path, capsys):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    gf = tmp_path / "gf.json"
    gf.write_text("[1,2,3]", encoding="utf-8")
    rc = ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf)])
    assert rc == 1
    assert "file -> reason" in capsys.readouterr().err


def test_the_summary_line_reports_the_drain_instrument(tmp_path, capsys):
    write_rule(tmp_path, "feedback_a.md", promoted="yes", promoted_date="2026-08-25",
               exit_path="exit1", reopen_gate=NUMERIC_GATE)
    gf = tmp_path / "gf.json"
    gf.write_text("{}", encoding="utf-8")
    ps.main(["--memory-dir", str(tmp_path), "--grandfather", str(gf)])
    out = capsys.readouterr().out
    assert "scanned 1 rules" in out
    assert "promoted 1 (1 dated)" in out
    assert "dispositioned 1" in out


# --- I6: the `promoted` token vocabulary (2026-09-21) --------------------------------

def test_I6_rejects_a_token_outside_the_vocabulary():
    """MEASURED on the live tier: 3 files opened with 'n/a' or 'SUPERSEDED'. Because
    scan_promotion_candidates deliberately fails OPEN on an unrecognised token -- it
    assumes a tier name -- each of those read as a COMPLETED promotion and left the
    backlog silently. The vocabulary has to be gated somewhere, and it cannot be there."""
    v = ps.check_file(
        "f.md", {"promoted": "n/a -- reference"}, grandfathered=False)
    assert any("I6" in x for x in v), v
    v = ps.check_file(
        "f.md", {"promoted": "SUPERSEDED 2026-08-21 -- the gate was deleted"},
        grandfathered=False)
    assert any("I6" in x for x in v), v


@pytest.mark.parametrize("value", ["no", "yes", "partial", "skill", "hook",
                                   "principle", "hard-rule",
                                   "yes -- hook tier, 2026-08-19",
                                   "partial -- open_draft.py reply mode (NOT proposed)"])
def test_I6_accepts_every_documented_token(value):
    """A qualifier after the token is the GOOD shape and must never be what fails.
    Tier names are included because scan_promotion_candidates reads a bare tier as a
    promotion, and that behaviour is pinned by its own tests."""
    v = ps.check_file("f.md", {"promoted": value}, grandfathered=False)
    assert not any("I6" in x for x in v), v


def test_I6_does_not_read_n_slash_a_as_the_tier_n():
    """Splitting the token on '/' would turn 'n/a' into 'n', and a one-letter token that
    matches nothing is a different error message than the one a reader needs."""
    assert ps.promoted_token("n/a -- reference") == "n/a"


def test_I6_keeps_a_hyphenated_tier_whole():
    assert ps.promoted_token("hard-rule") == "hard-rule"


def test_I6_is_silent_on_an_absent_promoted_key():
    v = ps.check_file("f.md", {}, grandfathered=False)
    assert not any("I6" in x for x in v), v


def test_promoted_token_returns_empty_when_there_is_no_leading_word():
    """The no-match branch. Without this the regex could stop matching entirely and
    every I5 check would silently pass, because '' is treated as 'no token declared'."""
    assert ps.promoted_token("") == ""
    assert ps.promoted_token("123 -- numeric") == ""
    assert ps.promoted_token("   ") == ""
    assert ps.promoted_token(None) == ""


# --- gate_names_a_number: the shapes people actually write (2026-09-21) --------------
# The original pattern was wrong in three ways at once and every one of them REJECTED a
# well-formed gate. That matters more than a missed match: the fix for an I4 violation is
# to edit the rule file, so a detector that rejects good gates makes the corpus worse when
# it is obeyed.

@pytest.mark.parametrize("gate", [
    "2nd time a correction is written into a data file",   # the corpus's own convention
    "3rd fire",
    "7th fire",                    # the literal list stopped at 6th
    "32nd fire",                   # a rule in this corpus sits at 31 occurrences
    "10th instance",
    "reopen at 3 fires",           # plural: (?:fire)\b could not match "fires"
    "2 more fires",
    "TRIPPED 2026-08-14 by fire 6",   # number AFTER the noun
    "GATE MET 2026-08-14: 2 fires in one session",
    "the third fire",
    "2nd catch",
    "3rd instance found OUTSIDE the scorer subsystem",
])
def test_gate_number_recognised(gate):
    assert ps.gate_names_a_number(gate) is True, gate


@pytest.mark.parametrize("gate", [
    "reopen on the next dated fire",      # the schema's own named anti-pattern
    "No structural gate set",
    "reopen when it happens again",
    "reopen if this recurs",
    "",
])
def test_gate_without_a_number_is_rejected(gate):
    assert ps.gate_names_a_number(gate) is False, gate


def test_gate_pattern_recognises_everything_the_old_one_did():
    """DIFFERENTIAL. A first attempt at this pattern dropped the standalone-ordinal
    branch, which the corpus uses constantly ('2nd time X happens'), and silently
    regressed 90+ files from passing to violating. Widening a matcher is not automatically
    safe: check the old shapes still match before trusting the new ones."""
    import re
    old = re.compile(
        r"\b(\d+\s*(?:more\s+)?(?:dated\s+)?(?:fire|occurrence)"
        r"|2nd|3rd|4th|5th|6th|second|third|fourth|fifth)\b", re.IGNORECASE)
    for gate in ("2nd time", "3rd", "4th", "5th", "6th", "second", "fifth",
                 "2 fires", "3 dated occurrences", "reopen on the 2nd"):
        if old.search(gate):
            assert ps.gate_names_a_number(gate) is True, f"regressed: {gate!r}"


# --- YAML block scalars in frontmatter (2026-09-21) ---------------------------------

def test_block_scalar_value_is_read_not_the_marker():
    """`reopen_gate: >-` puts the value on the FOLLOWING lines. The flat scrape stored
    the marker ">-" as the value, so one corpus file whose gate reads "4th fire, OR any
    fix shipped with a test that was never run against the reverted code" was reported as
    naming no number for as long as the check existed. A parser that returns a marker
    instead of a value invents a defect."""
    text = (
        "---\n"
        "name: x\n"
        "metadata:\n"
        "  reopen_gate: >-\n"
        "    4th fire, OR any fix shipped with a test that was never run\n"
        "    against the reverted code.\n"
        "  last_cited: 2026-08-25\n"
        "---\n\nbody\n")
    fm = ps.parse_frontmatter(text)
    assert fm["reopen_gate"].startswith("4th fire")
    assert "against the reverted code" in fm["reopen_gate"]
    assert ps.gate_names_a_number(fm["reopen_gate"]) is True
    # the key AFTER the block must still parse -- the folded lines must not swallow it
    assert fm["last_cited"] == "2026-08-25"


def test_literal_block_scalar_is_also_read():
    text = ("---\nname: x\nmetadata:\n  reopen_gate: |\n    3rd fire\n"
            "  promoted: no\n---\n\nbody\n")
    fm = ps.parse_frontmatter(text)
    assert "3rd fire" in fm["reopen_gate"]
    assert fm["promoted"] == "no"


def test_a_plain_value_is_unaffected_by_block_scalar_support():
    text = "---\nname: x\nmetadata:\n  reopen_gate: 3rd fire\n  promoted: no\n---\n\nb\n"
    fm = ps.parse_frontmatter(text)
    assert fm["reopen_gate"] == "3rd fire" and fm["promoted"] == "no"


def test_a_value_that_merely_starts_with_gt_is_not_a_block_marker():
    """'>= 3 fires' is a value, not a folding marker. Only a BARE marker folds."""
    text = "---\nname: x\nmetadata:\n  reopen_gate: '>= 3 fires'\n  promoted: no\n---\n\nb\n"
    fm = ps.parse_frontmatter(text)
    assert fm["reopen_gate"] == ">= 3 fires"
    assert fm["promoted"] == "no"


# --- I7: exit2 MEANS in MEMORY.md (2026-09-21) --------------------------------------

def test_I7_exit2_rule_absent_from_memory_md_is_a_violation():
    """exit2 is defined at the top of promotion_schema as 'a principle no gate can
    express, PROMOTED INTO ALWAYS-LOADED MEMORY.md'. I3 charges a detector as the price
    of admission; nothing checked that the rule was admitted. Measured 2026-09-21: 50
    rules claim exit2, 2 are in MEMORY.md."""
    v = ps.check_file("feedback_x.md",
                      {"promoted": "yes", "promoted_date": "2026-09-01",
                       "exit_path": "exit2", "detector_signature": "sig",
                       "reopen_gate": "3rd fire"},
                      grandfathered=False, in_memory_md=False)
    assert any("I7" in x for x in v), v


def test_I7_exit2_rule_present_in_memory_md_is_clean():
    v = ps.check_file("feedback_x.md",
                      {"promoted": "yes", "promoted_date": "2026-09-01",
                       "exit_path": "exit2", "detector_signature": "sig",
                       "reopen_gate": "3rd fire"},
                      grandfathered=False, in_memory_md=True)
    assert not any("I7" in x for x in v), v


def test_I7_cannot_run_without_sight_of_memory_md():
    """Unknowable is not a pass and not a failure. A caller pointed at a corpus with no
    MEMORY.md simply does not run this check."""
    v = ps.check_file("feedback_x.md",
                      {"promoted": "yes", "promoted_date": "2026-09-01",
                       "exit_path": "exit2", "detector_signature": "sig",
                       "reopen_gate": "3rd fire"},
                      grandfathered=False, in_memory_md=None)
    assert not any("I7" in x for x in v), v


def test_I7_does_not_fire_for_exit1_or_terminal():
    """Only exit2 claims the always-loaded channel."""
    for ep in ("exit1", "terminal"):
        v = ps.check_file("feedback_x.md",
                          {"promoted": "yes", "promoted_date": "2026-09-01",
                           "exit_path": ep, "reopen_gate": "3rd fire"},
                          grandfathered=False, in_memory_md=False)
        assert not any("I7" in x for x in v), (ep, v)


def test_scan_reads_memory_md_and_reports_I7(tmp_path):
    """End to end: scan() must read the channel once and pass the answer down."""
    mem = tmp_path / "memory"; mem.mkdir()
    (mem / "MEMORY.md").write_text("## Critical Context\n\n- nothing here\n", encoding="utf-8")
    (mem / "feedback_orphan.md").write_text(
        "---\nname: feedback_orphan\nmetadata:\n  occurrences: 2\n  promoted: yes\n"
        "  promoted_date: 2026-09-01\n  exit_path: exit2\n  detector_signature: sig\n"
        "  reopen_gate: \"3rd fire\"\n  last_cited: 2026-09-01\n---\n\nbody\n",
        encoding="utf-8")
    rep = ps.scan(mem, {})
    assert any("I7" in v for v in rep["violations"]), rep["violations"]


def test_scan_without_a_memory_md_does_not_invent_I7(tmp_path):
    mem = tmp_path / "memory"; mem.mkdir()
    (mem / "feedback_orphan.md").write_text(
        "---\nname: feedback_orphan\nmetadata:\n  occurrences: 2\n  promoted: yes\n"
        "  promoted_date: 2026-09-01\n  exit_path: exit2\n  detector_signature: sig\n"
        "  reopen_gate: \"3rd fire\"\n  last_cited: 2026-09-01\n---\n\nbody\n",
        encoding="utf-8")
    rep = ps.scan(mem, {})
    assert not any("I7" in v for v in rep["violations"]), rep["violations"]


# ---------------------------------------------------------------- I8 a completed exit1 is proven
#
# memory-hygiene v3 step 1: an exit1 record must name a concrete gate and carry evidence
# that the gate blocks its own origin. Every name below is a placeholder.

GATE = "tools/check_example.py"
TESTS = "tests/scripts/test_check_example.py"
EVIDENCE = f"{TESTS}::test_blocks_its_origin"

EVIDENCE_FILE = """\
import pytest
import check_example
import check_example as ce


def run(argv):
    return 2


def test_blocks_its_origin():
    assert check_example.check('origin') == 2


def test_via_alias():
    assert ce.check('origin') == 2


def test_runs_the_hook_as_a_subprocess():
    assert run(['tools/check_example.py', 'origin']) == 2


def test_asserts_nothing():
    check_example.check('origin')


def test_never_reaches_the_gate():
    assert 1 + 1 == 2


def test_raises_counts_as_an_assertion():
    with pytest.raises(TypeError):
        check_example.check()


@pytest.mark.parametrize("x", ["origin"])
def test_param(x):
    assert check_example.check(x) == 2


class TestCases:
    def test_in_a_class(self):
        assert check_example.check('origin') == 2


async def test_async_case():
    assert check_example.check('origin') == 2
"""


def _make_repo(tmp_path):
    """A throwaway repo holding gates of each kind and one evidence file."""
    root = tmp_path / "repo"
    (root / "tools" / "hooks").mkdir(parents=True)
    (root / "tests" / "scripts").mkdir(parents=True)
    (root / GATE).write_text("def check(x):\n    return 2\n", encoding="utf-8")
    (root / TESTS).write_text(EVIDENCE_FILE, encoding="utf-8")
    # I8 runs pytest on the cited node, so the throwaway repo resolves `import check_example`
    # the way this repo does: tools/ on the path, set by a conftest.
    (root / "tests/scripts/conftest.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))\n",
        encoding="utf-8")
    hook = root / "tools/hooks/pre-example"
    hook.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    hook.chmod(0o755)
    (root / "tools/hooks/not-executable").write_text("x\n", encoding="utf-8")
    (root / "tools/example-allow.json").write_text("{}\n", encoding="utf-8")
    (root / "framework").mkdir()
    (root / "framework/example.md").write_text("prose\n", encoding="utf-8")
    return root


@pytest.fixture()
def live_repo(tmp_path):
    """The throwaway repo with I8 asking real pytest whether the cited node collects and
    passes. Every test about collection, parameter ids, skips, or the run result uses this."""
    return _make_repo(tmp_path)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """The throwaway repo with pytest's verdict stubbed to "collects and passes", for tests
    about the gate's shape, the static reach check, and the assertion check. Each of those
    counterexamples is then rejected for the reason it names and nothing else; many are not
    runnable code (a string naming the gate path), and need not be. A stubbed verdict never
    ACCEPTS a node on its own: every clean expectation here is also a reach claim."""
    monkeypatch.setattr(ps, "_pytest_verdict", lambda root, node: None)
    return _make_repo(tmp_path)


def exit1(**extra):
    fm = {"promoted": "yes", "exit_path": "exit1", "promoted_date": "2026-11-06",
          "reopen_gate": "3rd fire"}
    fm.update(extra)
    return fm


def i8(fm, repo_root):
    return [v for v in ps.check_file("feedback_x.md", fm, grandfathered=False,
                                     repo_root=repo_root) if ": I8 " in v]


def test_I8_a_completed_exit1_without_gate_or_evidence_is_two_violations(repo):
    v = i8(exit1(), repo)
    assert len(v) == 2
    assert any("exit1_gate is missing" in x for x in v)
    assert any("exit1_evidence is missing" in x for x in v)


def test_I8_a_proven_exit1_is_clean(live_repo):
    assert ps.check_file("feedback_x.md", exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE),
                         grandfathered=False, repo_root=live_repo) == []


def test_I8_a_gate_with_a_suffix_and_prose_resolves_to_its_file(repo):
    gate = f"`{GATE}::rule_B11` blocks the origin shape"
    assert i8(exit1(exit1_gate=gate, exit1_evidence=f"`{EVIDENCE}`"), repo) == []


@pytest.mark.parametrize("gate", ["framework/example.md", "notes.TXT",
                                  "tools/example-allow.json"])
def test_I8_a_document_or_data_file_is_not_a_gate(repo, gate):
    # Exactly one violation: a gate that already failed is not ALSO reported as
    # unreached by the evidence, which would double-count one defect.
    v = i8(exit1(exit1_gate=gate, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "is not executable code" in v[0]


def test_I8_an_executable_extensionless_hook_is_a_gate(repo):
    ev = f"{TESTS}::test_runs_the_hook_as_a_subprocess"
    (repo / TESTS).write_text(EVIDENCE_FILE.replace("tools/check_example.py",
                                                    "tools/hooks/pre-example"), "utf-8")
    assert i8(exit1(exit1_gate="tools/hooks/pre-example", exit1_evidence=ev), repo) == []


def test_I8_an_extensionless_file_that_is_not_executable_is_not_a_gate(repo):
    v = i8(exit1(exit1_gate="tools/hooks/not-executable", exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "is not executable, so nothing runs it" in v[0]


def test_I8_a_gate_that_does_not_exist_is_a_violation(repo):
    v = i8(exit1(exit1_gate="tools/check_missing.py", exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "does not resolve to a file" in v[0]


@pytest.mark.parametrize("gate", ["/etc/hosts.py", "../repo/tools/check_example.py",
                                  "~/tools/check_example.py"])
def test_I8_a_gate_outside_the_repo_is_a_violation(repo, gate):
    v = i8(exit1(exit1_gate=gate, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "not a repo-relative path" in v[0]


@pytest.mark.parametrize("evidence", [
    "ran a replay, all blocked",
    TESTS,
    "tools/check_example.py::test_blocks_its_origin",
    f"{TESTS}::helper",
    "tests/../x/test_check_example.py::test_blocks_its_origin",
])
def test_I8_evidence_that_is_not_a_test_node_is_a_violation(repo, evidence):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=evidence), repo)
    assert len(v) == 1 and "is not a test node id" in v[0]


@pytest.mark.parametrize("evidence", [
    f"{TESTS}::test_param[origin]",
    f"{TESTS}::TestCases::test_in_a_class",
    f"{TESTS}::test_param",
    f"{TESTS}::test_via_alias",
    f"{TESTS}::test_runs_the_hook_as_a_subprocess",
    f"{TESTS}::test_raises_counts_as_an_assertion",
])
def test_I8_every_collectable_node_shape_that_reaches_the_gate_passes(live_repo, evidence):
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=evidence), live_repo) == []


def test_I8_an_async_test_without_a_plugin_is_not_evidence(live_repo):
    """pytest's answer, not a guess: with no async plugin the coroutine never runs its
    assertion, so pytest does not report it passed."""
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_async_case"), live_repo)
    assert len(v) == 1 and "pytest does not pass it" in v[0]


def test_I8_a_class_qualified_node_must_name_the_real_class(repo):
    """codex F2: the class segment was matched and then ignored, so a renamed class
    left a stale node reading as proven."""
    v = i8(exit1(exit1_gate=GATE,
                 exit1_evidence=f"{TESTS}::Nonexistent::test_in_a_class"), repo)
    assert len(v) == 1 and "is not defined in" in v[0]


def test_I8_a_method_is_not_found_at_module_level(repo):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_in_a_class"), repo)
    assert len(v) == 1 and "is not defined in" in v[0]


def test_I8_a_parameter_id_on_an_unparametrized_test_is_a_violation(live_repo):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE + "[case-1]"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


def test_I8_evidence_that_asserts_nothing_is_a_violation(repo):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_asserts_nothing"), repo)
    assert len(v) == 1 and "asserts nothing" in v[0]


def test_I8_evidence_whose_own_body_never_reaches_the_gate_is_a_violation(repo):
    """codex F1 / grok F1: the module imports the gate and a sibling test uses it, and
    neither is evidence about THIS node."""
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_never_reaches_the_gate"),
           repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_test_of_another_module_is_not_evidence_for_this_gate(repo):
    (repo / "tools/check_other.py").write_text("x = 1\n", encoding="utf-8")
    v = i8(exit1(exit1_gate="tools/check_other.py", exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate 'tools/check_other.py'" in v[0]


def test_I8_a_gate_name_that_only_prefixes_the_imported_module_does_not_count(repo):
    # "check_ex" is a prefix of "check_example", which is what the test imports.
    (repo / "tools/check_ex.py").write_text("x = 1\n", encoding="utf-8")
    v = i8(exit1(exit1_gate="tools/check_ex.py", exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_from_import_names_count_as_reaching_the_gate(repo):
    (repo / TESTS).write_text(
        "from tools.check_example import check as chk\n\n"
        "def test_blocks_its_origin():\n    assert chk('origin') == 2\n", "utf-8")
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo) == []


def test_I8_a_dotted_import_binds_its_top_package(repo):
    (repo / TESTS).write_text(
        "import tools.check_example\n\n"
        "def test_blocks_its_origin():\n"
        "    assert tools.check_example.check('origin') == 2\n", "utf-8")
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo) == []


def test_I8_an_unrelated_import_alias_does_not_reach_the_gate(repo):
    (repo / TESTS).write_text(
        "import other_module as check_example_like\nimport json as ce\n\n"
        "def test_blocks_its_origin():\n    assert ce.dumps(1)\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_an_import_of_a_module_whose_stem_differs_is_not_bound(repo):
    (repo / TESTS).write_text(
        "from pkg.other import check_example\n\n"
        "def test_blocks_its_origin():\n    assert check_example('origin') == 2\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_string_naming_another_file_does_not_reach_the_gate(repo):
    (repo / TESTS).write_text(
        "def test_blocks_its_origin():\n    assert run(['tools/other.py']) == 2\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_evidence_file_that_does_not_parse_is_a_violation(repo):
    (repo / TESTS).write_text("def test_blocks_its_origin(:\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "does not parse" in v[0]


def test_I8_an_evidence_file_that_does_not_exist_is_a_violation(repo):
    v = i8(exit1(exit1_gate=GATE,
                 exit1_evidence="tests/scripts/test_gone.py::test_blocks_its_origin"), repo)
    assert len(v) == 1 and "does not exist" in v[0]


def test_I8_an_evidence_test_that_is_not_defined_is_a_violation(repo):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_never_written"), repo)
    assert len(v) == 1 and "is not defined in" in v[0]


def test_I8_partial_is_held_too(repo):
    assert len(i8(exit1(promoted="partial -- one rule of a family"), repo)) == 2


def test_I8_grandfathering_CANNOT_waive_it(repo):
    v = ps.check_file("feedback_x.md", exit1(), grandfathered=True, repo_root=repo)
    assert sum(": I8 " in x for x in v) == 2


def test_I8_a_proposed_exit1_is_not_a_completed_one(repo):
    assert i8(exit1(promoted="no"), repo) == []


@pytest.mark.parametrize("ep", ["exit2", "terminal"])
def test_I8_does_not_fire_off_exit1(repo, ep):
    assert i8(exit1(exit_path=ep), repo) == []


def test_I8_without_a_repo_is_unverified_never_proven():
    """codex F3: with no repo the node cannot be resolved, and unknowable is not a pass."""
    assert len(i8(exit1(), None)) == 2
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), None)
    assert len(v) == 1 and "unverified, not proven" in v[0]
    assert len(i8(exit1(exit1_gate=GATE, exit1_evidence="a replay"), None)) == 1
    assert len(i8(exit1(exit1_gate="framework/x.md", exit1_evidence="a replay"), None)) == 2


def test_I8_check_file_defaults_to_the_real_repo():
    v = ps.check_file("feedback_x.md", exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE),
                      grandfathered=False)
    assert any("does not resolve to a file" in x for x in v)


def test_I8_a_real_gate_in_this_repo_resolves():
    """The same check against the real tree. If the module or this test moves, the
    exemplar a reader copies from breaks here first."""
    fm = exit1(exit1_gate="tools/promotion_schema.py",
               exit1_evidence="tests/scripts/test_promotion_schema.py::"
                              "test_I8_the_exemplar_node_reaches_its_gate")
    assert i8(fm, REPO_ROOT) == []


def test_I8_the_exemplar_node_reaches_its_gate():
    """Evidence for the exemplar above: this body names the module it tests."""
    import promotion_schema
    assert promotion_schema.check_file(
        "feedback_x.md", exit1(), grandfathered=False, repo_root=None)


def test_scan_reports_exit1_reach_and_the_summary_names_its_denominator(tmp_path, repo, capsys):
    mem = tmp_path / "mem"
    mem.mkdir()
    write_rule(mem, "feedback_proven.md", **exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE))
    write_rule(mem, "feedback_unproven.md", **exit1())
    write_rule(mem, "feedback_proposed.md", **exit1(promoted="no"))
    write_rule(mem, "feedback_other.md", **exit1(exit_path="terminal"))
    report = ps.scan(mem, {}, repo_root=repo)
    assert (report["exit1_completed"], report["exit1_proven"]) == (2, 1)
    assert sum(": I8 " in v for v in report["violations"]) == 2
    assert all(v.startswith("feedback_unproven.md") for v in report["violations"])

    gf = tmp_path / "gf.json"
    gf.write_text("{}", encoding="utf-8")
    # main() resolves against the real repo, where the placeholder gate does not exist,
    # so the proven record fails there: the summary line must count it as unproven.
    assert ps.main(["--memory-dir", str(mem), "--grandfather", str(gf)]) == 2
    assert "exit1 proven 0 of 2 completed" in capsys.readouterr().out


def test_I8_a_shell_gate_is_not_reached_by_importing_a_python_module_of_its_stem(repo):
    """Only a .py gate can be imported. A test that imports a Python module sharing the
    stem of a shell gate tests that module, not the script."""
    (repo / "tools/check_example.sh").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    v = i8(exit1(exit1_gate="tools/check_example.sh", exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]



# ---- round 2 of /verify (codex F1-F5, grok F1-F3): the static reach and collectability
# approximations were looser than the node they claimed to resolve.

def _body(repo, body, header=""):
    (repo / TESTS).write_text(header + "\n\ndef test_blocks_its_origin():\n" + body, "utf-8")
    return i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)


@pytest.mark.parametrize("path", [
    "tests/scripts/test_check_example.py",   # the test's own file shares the basename
    "tools/not_check_example.py",
    "/tmp/check_example.py",
])
def test_I8_a_string_sharing_only_the_basename_does_not_reach_the_gate(repo, path):
    v = _body(repo, f"    assert run([{path!r}]) == 2\n")
    assert len(v) == 1 and "never reaches the gate" in v[0]


@pytest.mark.parametrize("path", ["tools/check_example.py",
                                  "/abs/repo/tools/check_example.py",
                                  "python3 tools/check_example.py --x"])
def test_I8_a_string_naming_the_gate_path_reaches_it(repo, path):
    assert _body(repo, f"    assert run({path!r}) == 2\n") == []


def test_I8_a_same_stem_module_from_another_package_is_not_the_gate(repo):
    v = _body(repo, "    assert ce.check('origin') == 2\n",
              "import vendor.check_example as ce")
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_dotted_import_used_only_through_its_package_does_not_reach_the_gate(repo):
    v = _body(repo, "    assert tools.unrelated.helper() == 1\n", "import tools.check_example")
    assert len(v) == 1 and "never reaches the gate" in v[0]


@pytest.mark.parametrize("header", ["from check_example import check",
                                    "from tools.check_example import check"])
def test_I8_a_from_import_of_the_gate_reaches_it(repo, header):
    assert _body(repo, "    assert check('origin') == 2\n", header) == []


def test_I8_a_locally_rebound_name_is_not_the_imported_gate(repo):
    v = _body(repo, "    check_example = object()\n    assert check_example\n",
              "import check_example")
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_an_argument_that_shadows_the_import_is_not_the_gate(repo):
    (repo / TESTS).write_text(
        "import check_example\n\ndef test_blocks_its_origin(check_example):\n"
        "    assert check_example\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_class_pytest_does_not_collect_is_not_a_node(live_repo):
    (live_repo / TESTS).write_text(
        "import check_example\n\nclass Cases:\n    def test_blocks_its_origin(self):\n"
        "        assert check_example.check('origin') == 2\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE,
                 exit1_evidence=f"{TESTS}::Cases::test_blocks_its_origin"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


PARAM_FILE = """\
import pytest
import check_example

CASES = [1, 2]
IDS = ["a"]

@pytest.mark.parametrize("x", ["origin", 3, None])
def test_values(x):
    assert check_example.check(x)

@pytest.mark.parametrize("a,b", [("origin", 1), ("other", 2)])
def test_tuples(a, b):
    assert check_example.check(a)

@pytest.mark.parametrize("x", [1, 2], ids=["first", "second"])
def test_ids(x):
    assert check_example.check(x)

@pytest.mark.parametrize("x", [pytest.param(1, id="named"), pytest.param(2)])
def test_param_objects(x):
    assert check_example.check(x)

@pytest.mark.parametrize("x", CASES)
def test_non_literal(x):
    assert check_example.check(x)

@pytest.mark.parametrize("x", [1])
@pytest.mark.parametrize("y", [2])
def test_stacked(x, y):
    assert check_example.check(x)

@pytest.mark.flaky(reason="do not parametrize this")
def test_skipped(x):
    assert check_example.check(x)

@pytest.mark.parametrize("x", [{"k": 1}])
def test_dict_value(x):
    assert check_example.check(x)

@pytest.mark.parametrize("x", [1], ids=IDS)
def test_non_literal_ids(x):
    assert check_example.check(x)
"""


@pytest.mark.parametrize("node", ["test_values[origin]", "test_values[3]",
                                  "test_values[None]", "test_tuples[origin-1]",
                                  "test_ids[second]", "test_param_objects[named]",
                                  "test_param_objects[2]", "test_non_literal",
                                  "test_stacked",
                                  # Read from pytest itself. The static check had to fail
                                  # closed on these; pytest generates them.
                                  "test_non_literal[1]", "test_stacked[2-1]",
                                  "test_dict_value[x0]", "test_non_literal_ids[a]"])
def test_I8_a_parameter_id_pytest_generates_is_accepted(live_repo, node):
    (live_repo / TESTS).write_text(PARAM_FILE, "utf-8")
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::{node}"), live_repo) == []


@pytest.mark.parametrize("node", ["test_values[windows]", "test_tuples[origin]",
                                  "test_ids[1]", "test_param_objects[1]",
                                  "test_non_literal[x]", "test_stacked[1-2]",
                                  "test_skipped[x]"])
def test_I8_a_parameter_id_that_cannot_be_shown_to_exist_fails_closed(live_repo, node):
    (live_repo / TESTS).write_text(PARAM_FILE, "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::{node}"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


def test_I8_a_non_ascii_string_id_is_not_guessed(live_repo):
    (live_repo / TESTS).write_text(
        "import pytest\nimport check_example\n\n"
        "@pytest.mark.parametrize('x', ['caf\\u00e9'])\n"
        "def test_blocks_its_origin(x):\n    assert check_example.check(x)\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE + "[café]"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


def test_I8_a_test_class_that_does_not_exist_is_not_a_node(repo):
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::TestMissing::test_in_a_class"),
           repo)
    assert len(v) == 1 and "is not defined in" in v[0]


def test_I8_a_relative_import_of_an_unrelated_name_does_not_bind_the_gate(repo):
    v = _body(repo, "    assert check('origin') == 2\n", "from . import check")
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_an_attribute_or_constant_that_is_not_the_gate_does_not_reach_it(repo):
    v = _body(repo, "    assert other.attr == 2 and 3 == 3\n", "import tools.check_example")
    assert len(v) == 1 and "never reaches the gate" in v[0]



# ---- round 3 of /verify (codex F1-F2, grok F1-F2)

def test_I8_an_import_inside_a_sibling_test_binds_nothing_in_the_cited_node(repo):
    (repo / TESTS).write_text(
        "def test_sibling():\n    import check_example\n    assert check_example\n\n"
        "def test_blocks_its_origin():\n    assert check_example.check('origin') == 2\n",
        "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_an_import_inside_the_cited_node_binds(repo):
    assert _body(repo, "    import check_example\n    assert check_example.check(1)\n") == []


def test_I8_a_module_level_import_inside_a_try_block_binds(repo):
    header = "try:\n    import check_example\nexcept ImportError:\n    pass"
    assert _body(repo, "    assert check_example.check(1)\n", header) == []


def test_I8_an_import_inside_a_class_binds_nothing_at_module_level(repo):
    header = "class Helper:\n    import check_example"
    v = _body(repo, "    assert check_example.check(1)\n", header)
    assert len(v) == 1 and "never reaches the gate" in v[0]


@pytest.mark.parametrize("header", [
    'HOOK = REPO / "tools" / "check_example.py"',
    'HOOK = "tools/check_example.py"',
    'HOOK = Path(__file__).parents[2] / "tools/check_example.py"',
])
def test_I8_a_module_constant_naming_the_gate_path_reaches_it(repo, header):
    assert _body(repo, "    assert run([HOOK, 'origin']) == 2\n", header) == []


def test_I8_a_module_constant_naming_another_path_does_not_reach_the_gate(repo):
    v = _body(repo, "    assert run([HOOK, 'origin']) == 2\n",
              'HOOK = REPO / "tools" / "other.py"')
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_constant_assigned_inside_the_node_is_not_a_module_binding(repo):
    v = _body(repo, '    HOOK = "unrelated"\n    assert run(HOOK) == 2\n',
              'HOOK = "tools/check_example.py"')
    assert len(v) == 1 and "never reaches the gate" in v[0]


@pytest.mark.parametrize("decorator,node", [
    ('@pytest.mark.parametrize("x", [1, 1])', "test_blocks_its_origin[1]"),
    ('@pytest.mark.parametrize("x", [1, 2], ids=["a", "a"])', "test_blocks_its_origin[a]"),
])
def test_I8_a_duplicated_parameter_id_fails_closed(live_repo, decorator, node):
    (live_repo / TESTS).write_text(
        f"import pytest\nimport check_example\n\n{decorator}\n"
        "def test_blocks_its_origin(x):\n    assert check_example.check(x)\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::{node}"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


@pytest.mark.parametrize("promoted", ["hook", "skill -- landed", "n/a -- reference",
                                      "schema"])
def test_I8_holds_every_value_the_scanner_reads_as_completed(repo, promoted):
    """grok r3 F1: scan_promotion_candidates reads a bare tier as a completed promotion,
    so a bare tier on an exit1 was a way around I8."""
    assert len(i8(exit1(promoted=promoted), repo)) == 2


@pytest.mark.parametrize("promoted", ["no", "not yet", "false", "", "  "])
def test_I8_skips_values_the_scanner_reads_as_unpromoted(repo, promoted):
    assert i8(exit1(promoted=promoted), repo) == []


def test_I8_population_covers_everything_the_weekly_scanner_counts_as_done():
    """Every value the scanner drops from the backlog must be held by I8, or a record can
    leave the backlog unproven. `partial` stays in the backlog AND is held by I8."""
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import scan_promotion_candidates as spc
    for v in ["yes", "partial", "partial -- half", "hook", "skill x", "n/a", "no",
              "not", "false x", "no -- CORRECTED"]:
        if spc.is_promoted({"promoted": v}):
            assert ps.claims_a_landed_gate(v), v
    assert ps.claims_a_landed_gate("partial") and not spc.is_promoted({"promoted": "partial"})
    assert not ps.claims_a_landed_gate("no -- CORRECTED")


def test_scan_counts_a_bare_tier_exit1_as_completed(tmp_path, repo):
    mem = tmp_path / "mem"
    mem.mkdir()
    write_rule(mem, "feedback_tier.md", **exit1(promoted="hook"))
    report = ps.scan(mem, {}, repo_root=repo)
    assert (report["exit1_completed"], report["exit1_proven"]) == (1, 0)


def test_I8_a_function_defined_inside_a_module_level_if_binds_nothing(repo):
    header = "if True:\n    def helper():\n        import check_example"
    v = _body(repo, "    assert check_example.check(1)\n", header)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_module_constant_inside_a_try_block_binds(repo):
    header = 'try:\n    HOOK = "tools/check_example.py"\nexcept Exception:\n    pass'
    assert _body(repo, "    assert run([HOOK]) == 2\n", header) == []


# ---- round 4 of /verify (codex F1-F2)

@pytest.mark.parametrize("rebind", [
    "check_example = object()",
    "def check_example():\n    return 1",
    "class check_example:\n    pass",
    "from other import check_example",
    "import other as check_example",
    "for check_example in []:\n    pass",
    "with open('x') as check_example:\n    pass",
    "try:\n    pass\nexcept Exception as check_example:\n    pass",
    "try:\n    import check_example\nexcept ImportError:\n    check_example = None",
    "if True:\n    check_example = 1",
    "if True:\n    def check_example():\n        return 1",
    "if (check_example := 1):\n    pass",
])
def test_I8_a_module_level_rebinding_of_the_import_does_not_reach_the_gate(repo, rebind):
    v = _body(repo, "    assert check_example.check(1)\n", "import check_example\n" + rebind)
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_module_level_rebinding_of_a_dotted_package_drops_its_chain(repo):
    v = _body(repo, "    assert tools.check_example.check(1)\n",
              "import tools.check_example\ntools = object()")
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_unrelated_module_bindings_leave_the_gate_name_alone(repo):
    header = ("import os, check_example\nfrom json import dumps\nX = 1\n"
              "for i in []:\n    pass\nwith open('x') as fh:\n    pass\n"
              "try:\n    pass\nexcept Exception as err:\n    pass\n"
              "try:\n    pass\nexcept Exception:\n    pass\n"
              "while False:\n    pass\nif X:\n    Y = 2\n"
              "def helper():\n    return 1\nclass Other:\n    pass")
    assert _body(repo, "    assert check_example.check(1)\n", header) == []


def test_I8_a_gate_path_constant_is_not_dropped_as_a_rebinding(repo):
    header = 'import check_example\nHOOK = "tools/check_example.py"'
    assert _body(repo, "    assert run([HOOK]) == 2\n", header) == []


def test_I8_a_test_class_with_init_is_not_collected(live_repo):
    (live_repo / TESTS).write_text(
        "import check_example\n\nclass TestCases:\n    def __init__(self):\n        pass\n"
        "    def test_blocks_its_origin(self):\n        assert check_example.check(1)\n",
        "utf-8")
    v = i8(exit1(exit1_gate=GATE,
                 exit1_evidence=f"{TESTS}::TestCases::test_blocks_its_origin"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


def test_I8_an_unrelated_import_inside_the_node_does_not_reach_the_gate(repo):
    v = _body(repo, "    import json as ce\n    assert ce.dumps(1)\n")
    assert len(v) == 1 and "never reaches the gate" in v[0]


def test_I8_a_method_or_nested_def_named_like_the_import_is_not_a_module_rebinding(repo):
    header = ("import check_example\nclass Other:\n    def check_example(self):\n"
              "        return 1\ndef helper():\n    def check_example():\n        return 1")
    assert _body(repo, "    assert check_example.check(1)\n", header) == []


# ---- round 5 of /verify (codex F1-F2, grok F1). These fixes postdate the last review.

def test_I8_a_test_class_with_new_is_not_collected(live_repo):
    (live_repo / TESTS).write_text(
        "import check_example\n\nclass TestCases:\n    def __new__(cls):\n"
        "        return object.__new__(cls)\n"
        "    def test_blocks_its_origin(self):\n        assert check_example.check(1)\n",
        "utf-8")
    v = i8(exit1(exit1_gate=GATE,
                 exit1_evidence=f"{TESTS}::TestCases::test_blocks_its_origin"), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


@pytest.mark.parametrize("src,node", [
    ("@pytest.mark.skip\ndef test_blocks_its_origin():\n    assert check_example.check(1)\n",
     EVIDENCE),
    ("@pytest.mark.skip(reason='later')\ndef test_blocks_its_origin():\n"
     "    assert check_example.check(1)\n", EVIDENCE),
    ("pytestmark = pytest.mark.skip\n\ndef test_blocks_its_origin():\n"
     "    assert check_example.check(1)\n", EVIDENCE),
    ("pytestmark = [pytest.mark.slow, pytest.mark.skip('x')]\n\n"
     "def test_blocks_its_origin():\n    assert check_example.check(1)\n", EVIDENCE),
    ("@pytest.mark.skip\nclass TestCases:\n    def test_blocks_its_origin(self):\n"
     "        assert check_example.check(1)\n", f"{TESTS}::TestCases::test_blocks_its_origin"),
])
def test_I8_an_unconditionally_skipped_test_is_not_evidence(live_repo, src, node):
    (live_repo / TESTS).write_text("import pytest\nimport check_example\n\n" + src, "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=node), live_repo)
    assert len(v) == 1 and "pytest does not pass it (1 skipped)" in v[0]


@pytest.mark.parametrize("src", [
    "@pytest.mark.skipif(sys.platform == 'win32', reason='posix')\n"
    "def test_blocks_its_origin():\n    assert check_example.check(1)\n",
    "pytestmark = pytest.mark.slow\n\ndef test_blocks_its_origin():\n"
    "    assert check_example.check(1)\n",
    "OTHER = pytest.mark.skip\n\ndef test_blocks_its_origin():\n"
    "    assert check_example.check(1)\n",
    "@pytest.mark.skip\nclass TestOther:\n    pass\n\n"
    "def test_blocks_its_origin():\n    assert check_example.check(1)\n",
])
def test_I8_a_conditional_skip_or_an_unrelated_mark_is_not_a_skip(live_repo, src):
    (live_repo / TESTS).write_text("import sys\nimport pytest\nimport check_example\n\n" + src,
                                   "utf-8")
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo) == []


def test_I8_a_decorator_string_naming_the_gate_is_not_the_body_reaching_it(repo):
    """grok r5 F1: a parametrize list naming the gate path made any node in the file
    'reach' it, while the body never touched the gate."""
    (repo / TESTS).write_text(
        "import pytest\n\n@pytest.mark.parametrize('p', ['tools/check_example.py'])\n"
        "def test_blocks_its_origin(p):\n    assert p\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE + "[tools/check_example.py]"), repo)
    assert any("never reaches the gate" in x for x in v)


def test_I8_an_assert_only_in_a_decorator_is_not_an_assertion(repo):
    (repo / TESTS).write_text(
        "import pytest\nimport check_example\n\n"
        "@pytest.mark.parametrize('x', [pytest.raises])\n"
        "def test_blocks_its_origin(x):\n    check_example.check(x)\n", "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), repo)
    assert len(v) == 1 and "asserts nothing" in v[0]


# ---- I8 asks pytest (Nick's decision 2026-11-06), which retires the static-guess class ----

def _live(live_repo, src, node=EVIDENCE):
    (live_repo / TESTS).write_text("import pytest\nimport check_example\n\n" + src, "utf-8")
    return i8(exit1(exit1_gate=GATE, exit1_evidence=node), live_repo)


def test_I8_a_fixture_named_test_is_not_a_node(live_repo):
    """11.F1 (r6): a @pytest.fixture named test_* parsed as a test. pytest does not collect
    a fixture, so the static guess called a non-node proven."""
    v = _live(live_repo, "@pytest.fixture\ndef test_blocks_its_origin():\n"
                         "    assert check_example.check(1)\n")
    assert len(v) == 1 and "pytest does not collect it" in v[0]


@pytest.mark.parametrize("cond", ["True", "1 == 1", "'True'"])
def test_I8_a_literal_true_skipif_is_not_evidence(live_repo, cond):
    """11.F2 (r6): skipif was read as conditional and allowed, but a literal-true
    condition skips every run, so the assertion never executes."""
    v = _live(live_repo, f"@pytest.mark.skipif({cond}, reason='x')\n"
                         "def test_blocks_its_origin():\n    assert check_example.check(1)\n")
    assert len(v) == 1 and "pytest does not pass it (1 skipped)" in v[0]


@pytest.mark.parametrize("body", [
    "    check_example.check(pytest.raises)\n",
    "    r = check_example.raises if hasattr(check_example, 'raises') else None\n"
    "    check_example.check(r)\n",
    "    check_example.check(1)\n    pytest.raises\n",
])
def test_I8_an_attribute_named_raises_is_not_an_assertion(repo, body):
    """11.F3 (r6): any attribute named `raises` counted as an assertion. Only an assert
    statement or a pytest.raises(...) CALL is one."""
    v = _body(repo, body, header="import pytest\nimport check_example")
    assert len(v) == 1 and "asserts nothing" in v[0]


def test_I8_a_pytest_raises_call_without_with_is_an_assertion(repo):
    assert _body(repo, "    pytest.raises(TypeError, check_example.check)\n",
                 header="import pytest\nimport check_example") == []


def test_I8_a_raises_call_on_another_object_is_not_an_assertion(repo):
    v = _body(repo, "    check_example.check(1)\n    other.raises(TypeError)\n",
              header="import check_example\nimport other")
    assert len(v) == 1 and "asserts nothing" in v[0]


def test_I8_a_failing_test_is_not_evidence(live_repo):
    v = _live(live_repo, "def test_blocks_its_origin():\n    assert check_example.check(1) == 0\n")
    assert len(v) == 1 and "pytest does not pass it (1 failed)" in v[0]


def test_I8_a_setup_error_is_not_evidence(live_repo):
    v = _live(live_repo, "@pytest.fixture\ndef broken():\n    raise RuntimeError('x')\n\n"
                         "def test_blocks_its_origin(broken):\n"
                         "    assert check_example.check(1)\n")
    assert len(v) == 1 and "pytest does not pass it (1 error)" in v[0]


def test_I8_an_xfailed_test_is_not_evidence(live_repo):
    v = _live(live_repo, "@pytest.mark.xfail\ndef test_blocks_its_origin():\n"
                         "    assert check_example.check(1) == 0\n")
    assert len(v) == 1 and "pytest does not pass it (1 xfailed)" in v[0]


def test_I8_an_xpassed_test_is_not_evidence(live_repo):
    """An xfail that happens to pass reports `xpassed`, not `passed`: the author expected
    it to fail, so it is not a claim that the gate blocks."""
    v = _live(live_repo, "@pytest.mark.xfail\ndef test_blocks_its_origin():\n"
                         "    assert check_example.check(1)\n")
    assert len(v) == 1 and "pytest does not pass it" in v[0]


def test_I8_an_idless_parametrized_node_with_one_skipped_case_is_not_evidence(live_repo):
    v = _live(live_repo, "@pytest.mark.parametrize('x', [1, pytest.param(2, marks="
                         "pytest.mark.skip)])\ndef test_blocks_its_origin(x):\n"
                         "    assert check_example.check(x)\n")
    assert len(v) == 1 and "pytest does not pass it (1 skipped)" in v[0]


def test_I8_a_module_that_fails_to_collect_is_not_evidence(live_repo):
    v = _live(live_repo, "@pytest.mark.parametrize('x', ids=['a'])\n"
                         "def test_blocks_its_origin(x):\n    assert check_example.check(x)\n")
    assert len(v) == 1 and "pytest does not collect it" in v[0]


def test_I8_a_fixture_error_on_an_unparametrized_test_is_not_evidence(live_repo):
    (live_repo / TESTS).write_text(PARAM_FILE, "utf-8")
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=f"{TESTS}::test_skipped"), live_repo)
    assert len(v) == 1 and "pytest does not pass it" in v[0]


def test_I8_output_a_passing_test_prints_is_not_read_as_the_result(live_repo):
    """Only pytest's final summary line is the result. -rA echoes captured stdout, so a
    passing test that prints "3 failed" must not be rejected."""
    assert _live(live_repo, "def test_blocks_its_origin():\n    print('3 failed, 2 skipped')\n"
                            "    assert check_example.check(1)\n") == []


def test_I8_the_callers_PYTEST_ADDOPTS_does_not_change_the_answer(live_repo, monkeypatch):
    """-qq makes --collect-only print per-file counts instead of node ids, which read as
    "not collected"; -x or -n change the run. The caller's options are not the node's."""
    monkeypatch.setenv("PYTEST_ADDOPTS", "-qq")
    assert i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo) == []


@pytest.mark.parametrize("phase", [0, 1])
def test_I8_pytest_that_cannot_run_is_unverified_never_proven(live_repo, monkeypatch, phase):
    real = ps._pytest
    calls = []

    def fake(root, *args):
        calls.append(args)
        return (-1, "timed out") if len(calls) > phase else real(root, *args)
    monkeypatch.setattr(ps, "_pytest", fake)
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo)
    assert len(v) == 1 and "pytest could not run (timed out)" in v[0] and "unverified" in v[0]


def test_I8_pytest_is_run_in_the_repo_with_a_timeout(live_repo, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw, cmd=cmd)
        raise ps.subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(ps.subprocess, "run", fake_run)
    rc, _ = ps._pytest(live_repo, "--collect-only", "-q", EVIDENCE)
    assert rc == -1
    assert seen["cwd"] == str(live_repo) and seen["timeout"] == ps.PYTEST_TIMEOUT > 0
    assert seen["cmd"][:3] == [sys.executable, "-m", "pytest"] and seen["cmd"][-1] == EVIDENCE


def test_I8_a_nonzero_exit_with_a_passed_count_is_not_evidence(live_repo, monkeypatch):
    outputs = iter([(0, f"{EVIDENCE}\n1 test collected"), (1, "1 passed in 0.01s")])
    monkeypatch.setattr(ps, "_pytest", lambda root, *a: next(outputs))
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo)
    assert len(v) == 1 and "pytest does not pass it (exit 1)" in v[0]


def test_I8_a_run_that_reports_no_passed_test_is_not_evidence(live_repo, monkeypatch):
    outputs = iter([(0, f"{EVIDENCE}\n1 test collected"), (0, "1 deselected in 0.01s")])
    monkeypatch.setattr(ps, "_pytest", lambda root, *a: next(outputs))
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo)
    assert len(v) == 1 and "pytest does not pass it" in v[0]


def test_I8_a_listed_node_that_only_prefixes_the_cited_one_is_not_it(live_repo, monkeypatch):
    """`test_x_more` listed is not `test_x`; only `test_x` or `test_x[...]` is."""
    outputs = iter([(0, f"{EVIDENCE}_more\n1 test collected")])
    monkeypatch.setattr(ps, "_pytest", lambda root, *a: next(outputs))
    v = i8(exit1(exit1_gate=GATE, exit1_evidence=EVIDENCE), live_repo)
    assert len(v) == 1 and "pytest does not collect it" in v[0]


# ---- reads_as_unpromoted: the one definition the backlog and I8 share ----

@pytest.mark.parametrize("value,unpromoted", [
    ("no", True), ("No", True), ("not", True), ("false", True), ("no -- CORRECTED", True),
    ("not yet", True), ("not_yet", False), ("", True), ("   ", True), ("0", True),
    (None, True), ("none", False), ("notation", False), ("nothing landed", False),
    ("yes", False), ("hook", False), ("partial", False), ("falsehood", False),
])
def test_reads_as_unpromoted(value, unpromoted):
    assert ps.reads_as_unpromoted(value) is unpromoted


@pytest.mark.parametrize("value", ["no", "not yet", "not_yet", "none", "notation",
                                   "no -- reason", "false", "", "0", "yes", "hook",
                                   "partial -- half", "skill x"])
def test_scanner_and_I8_agree_on_every_value(repo, value):
    """Grok r6 P1: `not_yet` left the backlog yet skipped I8. Now a value either stays in
    the backlog or is held by I8 (partial is both), never neither."""
    import scan_promotion_candidates as spc
    in_backlog = not spc.is_promoted({"promoted": value})
    held_by_i8 = len(i8(exit1(promoted=value), repo)) > 0
    assert in_backlog or held_by_i8, value
    assert held_by_i8 is ps.claims_a_landed_gate(value)
    assert spc._ps_reads_as_unpromoted is ps.reads_as_unpromoted  # one definition, imported


def test_asserts_returns_a_bool():
    """_asserts is a predicate: False, not a falsy None, when the body asserts nothing."""
    import ast
    tree = ast.parse("def test_a():\n    f()\n\ndef test_b():\n    assert f()\n")
    a, b = tree.body
    assert ps._asserts(a) is False and ps._asserts(b) is True


# ---------------------------------------------------------------- Q23 reach: break the gate
#
# Nick, 2026-11-28 (Q23): reach is not inferred from the test's text. The gate is broken on
# purpose, one mutant at a time, on lines the cited node executes, and the node must fail.
# Each test below runs real pytest in a throwaway git repo. Every name is a placeholder.

import subprocess  # noqa: E402

REACH_GATE = """\
def blocks(text):
    if text == "bad":
        return 2
    return 0


def describe(text):
    return "checked " + text


def guarded(text):
    if text is None:
        raise ValueError("no text")
    return len(text)


def checked(text):
    if text == "":
        text = None
    assert text is not None, "need text"
    return 1


def _table():
    return {"bad": 2}


TABLE = _table()
"""

REACH_TESTS = """\
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import gate_example


def test_blocks_bad():
    assert gate_example.blocks("bad") == 2


def test_calls_but_checks_nothing_about_the_result():
    gate_example.blocks("bad")
    assert True


def test_never_calls_the_gate():
    assert 1 + 1 == 2


def test_is_red():
    assert gate_example.blocks("bad") == 0


def test_calls_guarded_and_checks_nothing():
    gate_example.guarded("ok")


def test_calls_checked_and_checks_nothing():
    gate_example.checked("ok")


def test_reads_the_gate_source():
    src = (Path(__file__).resolve().parents[2] / "tools" / "gate_example.py").read_text()
    assert "return 2" in src


def test_asserts_on_a_constant_built_at_import():
    assert gate_example.TABLE == {"bad": 2}


def test_prints_a_fake_crash_line():
    print(f"{Path(__file__).resolve()}:1: assert False")
    gate_example.guarded("ok")


def test_reads_the_gate_quotes():
    src = (Path(__file__).resolve().parents[2] / "tools" / "gate_example.py").read_text()
    assert 'text == "bad"' in src


def test_runs_the_gate_in_a_scrubbed_child():
    import subprocess
    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'tools'); "
                        "import gate_example; sys.exit(gate_example.blocks('bad'))"],
                       cwd=str(root), env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 2
"""


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture()
def reach_repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "scripts").mkdir(parents=True)
    (root / "tools" / "gate_example.py").write_text(REACH_GATE, encoding="utf-8")
    (root / "tests" / "scripts" / "test_gate_example.py").write_text(REACH_TESTS,
                                                                     encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-qm", "fixture")
    return root


REACH_NODE = "tests/scripts/test_gate_example.py::{}"


def _reach(root, test, cap=ps.REACH_CAP):
    return ps.measure_reach(root, "feedback_x.md", "tools/gate_example.py",
                            REACH_NODE.format(test), cap=cap, scratch_parent=root.parent)


def test_reach_a_node_that_fails_when_the_gate_breaks_is_proven(reach_repo):
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["verdict"] == "proven", row
    assert row["mutant"]["function"] == "blocks"
    assert row["kill_kind"] == "assertion"
    assert row["gate_sha256"] == ps.file_sha256(reach_repo / "tools" / "gate_example.py")
    assert row["test_sha256"] == ps.file_sha256(
        reach_repo / "tests" / "scripts" / "test_gate_example.py")


def test_reach_a_node_that_runs_the_gate_but_survives_every_mutant_is_not_proven(reach_repo):
    row = _reach(reach_repo, "test_calls_but_checks_nothing_about_the_result")
    assert row["verdict"] == "not_proven_survived", row
    assert row["survived"] == row["candidates"] > 0


def test_reach_no_recorded_gate_line_is_unknown_so_every_function_mutant_runs(reach_repo):
    """A missing line record is UNKNOWN (mutation_linemap): a child with a scrubbed
    environment records nothing. So no recorded line never reads as "executes nothing";
    every function-level mutant runs, and the node's failures decide."""
    row = _reach(reach_repo, "test_never_calls_the_gate")
    # Every mutant survived, and with no record that cannot tell "never runs the gate"
    # from "runs it and checks nothing": its own verdict, never not_proven_unreached (org 1e).
    assert row["verdict"] == "unknown_recorder_gap", row
    assert row["coverage"] == "none_recorded" and row["candidates"] == row["survived"] > 0


def test_reach_a_gate_run_by_a_scrubbed_child_is_still_proven(reach_repo):
    row = _reach(reach_repo, "test_runs_the_gate_in_a_scrubbed_child")
    assert row["verdict"] == "proven", row
    assert row["coverage"] == "none_recorded" and row["mutant"]["function"] == "blocks"


def test_reach_a_red_node_is_not_runnable_and_no_mutant_runs(reach_repo):
    row = _reach(reach_repo, "test_is_red")
    assert row["verdict"] == "not_runnable", row
    assert "baseline" in row["reason"]
    assert row.get("mutant") is None


def test_reach_hitting_the_cap_is_its_own_verdict_never_plain_not_proven(reach_repo):
    row = _reach(reach_repo, "test_calls_but_checks_nothing_about_the_result", cap=1)
    assert row["verdict"] == "not_proven_cap", row
    assert row["reason"] == "not proven: cap 1 reached, 1 survived"


def test_reach_removes_its_scratch_worktree_and_leaves_the_gate_untouched(reach_repo):
    before = _git(reach_repo, "worktree", "list")
    gate = (reach_repo / "tools" / "gate_example.py").read_text(encoding="utf-8")
    _reach(reach_repo, "test_blocks_bad")
    assert _git(reach_repo, "worktree", "list") == before
    assert (reach_repo / "tools" / "gate_example.py").read_text(encoding="utf-8") == gate
    assert not [p for p in reach_repo.parent.iterdir() if p.name.startswith("reach-")]


def test_reach_module_level_lines_are_never_candidates():
    src = "import os\nif os.sep == '/':\n    X = 1\n\ndef f(a):\n    if a:\n        return 1\n"
    cands = ps.reach_candidates(src, covered={1, 2, 3, 5, 6, 7})
    assert cands and all(c[3] == "f" for c in cands)


def test_reach_ledger_appends_and_the_newest_row_per_rule_wins(tmp_path):
    led = tmp_path / "out" / "reach.jsonl"
    ps.append_reach(led, {"rule": "feedback_x.md", "verdict": "not_runnable"})
    ps.append_reach(led, {"rule": "feedback_y.md", "verdict": "proven"})
    ps.append_reach(led, {"rule": "feedback_x.md", "verdict": "proven"})
    rows = ps.load_reach(led)
    assert rows["feedback_x.md"]["verdict"] == "proven"
    assert len(led.read_text().splitlines()) == 3


def test_reach_snapshot_names_the_folder_and_counts_its_rule_files(tmp_path):
    write_rule(tmp_path, "feedback_a.md", promoted="no")
    write_rule(tmp_path, "feedback_b.md", promoted="no")
    (tmp_path / "MEMORY.md").write_text("x", encoding="utf-8")
    snap = ps.memory_snapshot(tmp_path)
    assert snap["files"] == 2 and snap["path"] == str(tmp_path.resolve())
    assert snap["newest_mtime"]


def test_reach_a_node_killed_only_by_crashes_is_not_proven(reach_repo):
    """Grok r1 F1 (2026-11-28): a mutant that makes the gate RAISE fails the node without
    the node checking anything. That shows the node runs the gate, not that it checks it,
    so it is never "proven"."""
    row = _reach(reach_repo, "test_calls_guarded_and_checks_nothing")
    assert row["verdict"] == "not_proven_error_only", row
    assert row["error_kills"] >= 1 and row.get("mutant") is None


@pytest.mark.parametrize("gate", ["../escape/gate_example.py", "/tmp/gate_example.py"])
def test_reach_a_gate_path_outside_the_repo_is_refused_before_any_write(reach_repo, gate):
    """Grok r1 F2 (2026-11-28): the mutant is written to <worktree>/<gate>, so a path that
    climbs out would rewrite a file outside the scratch worktree."""
    outside = reach_repo.parent / "escape" / "gate_example.py"
    outside.parent.mkdir()
    outside.write_text(REACH_GATE, encoding="utf-8")
    before = ps.file_sha256(outside)
    row = ps.measure_reach(reach_repo, "feedback_x.md", gate,
                           REACH_NODE.format("test_blocks_bad"),
                           scratch_parent=reach_repo.parent)
    assert row["verdict"] == "not_runnable" and "escapes" in row["reason"], row
    assert ps.file_sha256(outside) == before


def test_reach_an_assert_that_fires_inside_the_gate_is_not_the_nodes_check(reach_repo):
    """Fable r1 F1 (2026-11-28): a mutant can make the GATE's own assert fire. The node
    asserted nothing, so that failure is a crash in code it runs, not a check it makes."""
    row = _reach(reach_repo, "test_calls_checked_and_checks_nothing")
    assert row["verdict"] == "not_proven_error_only", row
    assert row["first_error_kill"]["function"] == "checked"


def test_reach_a_gate_that_is_not_python_is_not_runnable(reach_repo):
    """Fable r1 F2 (2026-11-28): I8 accepts .sh and extensionless gates, and the mutation
    operators are Python AST operators."""
    sh = reach_repo / "tools" / "gate_example.sh"
    sh.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    _git(reach_repo, "add", "-A")
    _git(reach_repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-qm", "sh gate")
    row = ps.measure_reach(reach_repo, "feedback_x.md", "tools/gate_example.sh",
                           REACH_NODE.format("test_blocks_bad"),
                           scratch_parent=reach_repo.parent)
    assert row["verdict"] == "not_runnable" and "not Python" in row["reason"], row


def test_reach_main_records_a_crashing_rule_and_measures_the_rest(tmp_path, monkeypatch, capsys):
    mem = tmp_path / "mem"
    mem.mkdir()
    for n in ("feedback_a.md", "feedback_b.md"):
        write_rule(mem, n, promoted="yes", exit_path="exit1", promoted_date="2026-11-28",
                   reopen_gate="3rd fire", exit1_gate="tools/x.py",
                   exit1_evidence="tests/scripts/test_x.py::test_x")
    def fake(root, rule, gate, node, cap=80):
        if rule == "feedback_a.md":
            raise SyntaxError("boom")
        return {"rule": rule, "verdict": "proven"}
    monkeypatch.setattr(ps, "measure_reach", fake)
    led = tmp_path / "led.jsonl"
    assert ps.reach_main(["--memory-dir", str(mem), "--ledger", str(led)]) == 0
    rows = ps.load_reach(led)
    assert rows["feedback_a.md"]["verdict"] == "not_runnable"
    assert "SyntaxError" in rows["feedback_a.md"]["reason"]
    assert rows["feedback_b.md"]["verdict"] == "proven"


def test_reach_rows_name_the_tool_commit_that_measured_them(reach_repo):
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["tool_commit"] == ps.tool_commit()
    assert len(row["tool_commit"].split("+")[0]) == 40


def test_reach_a_node_that_only_reads_the_gate_source_is_never_proven(reach_repo):
    """Grok narrow F1 (2026-11-28): a mutant changes the gate's TEXT, so a node asserting on
    the text fails without running the gate. Proof needs the mutated function to have run."""
    row = _reach(reach_repo, "test_reads_the_gate_source")
    assert row["verdict"] != "proven", row
    assert row["unexecuted_kills"] >= 1


def test_reach_a_function_run_only_at_import_is_not_a_candidate(reach_repo):
    """Fable narrow F2 (2026-11-28): breaking a function that builds a module constant at
    import shows the node imports the gate, which is the inference reach replaces."""
    row = _reach(reach_repo, "test_asserts_on_a_constant_built_at_import")
    assert row["verdict"] != "proven", row


def test_reach_a_printed_crash_line_is_not_read_as_the_nodes_assertion(reach_repo):
    """Grok narrow F2 (2026-11-28): the classifier must read pytest's report, not the
    node's own prints."""
    row = _reach(reach_repo, "test_prints_a_fake_crash_line")
    assert row["verdict"] == "not_proven_error_only", row


def test_tool_commit_is_dirty_when_any_tool_it_runs_on_is_edited(tmp_path):
    """Fable narrow F1 (2026-11-28): the operators, the recorder and the ledger path come
    from three other files; an edit to any of them changes what measured a row."""
    root = tmp_path / "r"
    (root / "tools").mkdir(parents=True)
    files = [f"tools/{m}.py" for m in ps.REACH_TOOL_MODULES]
    for f in files:
        (root / f).write_text("x = 1\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "x")
    assert not ps.tool_commit(root, files).endswith("+dirty")
    for f in files:
        (root / f).write_text("x = 2\n", encoding="utf-8")
        assert ps.tool_commit(root, files).endswith("+dirty"), f
        _git(root, "checkout", "-q", "--", f)


def test_reach_tool_files_are_the_four_imported_modules_in_this_repo():
    files = ps.reach_tool_files(REPO_ROOT)
    assert [Path(f).name for f in files] == [f"{m}.py" for m in ps.REACH_TOOL_MODULES]
    assert all(not Path(f).is_absolute() for f in files)


# ------------------------------------------- reach: branches the line map left unrecorded
# S5 successor, 2026-11-28: a line map of the 200 changed-line mutants found these branches
# with no recorded test, and the parked mutation run measured 12 of its first 25 surviving.

SCRIPT = REPO_ROOT / "tools" / "promotion_schema.py"


def _load_from_outside(tmp_path, preinsert: bool):
    """Import the module in a child with tools/ off sys.path (-I, cwd outside the repo)."""
    tools = str(REPO_ROOT / "tools")
    code = ("import importlib.util, sys\n"
            + (f"sys.path.insert(0, {tools!r})\n" if preinsert else "")
            + f"spec = importlib.util.spec_from_file_location('ps_probe', {str(SCRIPT)!r})\n"
            "m = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(m)\n"
            "import vault_paths\n"
            f"print(sys.path.count({tools!r}))\n")
    return subprocess.run([sys.executable, "-I", "-c", code], cwd=str(tmp_path),
                          capture_output=True, text=True, timeout=60)


def test_reach_importing_the_module_puts_its_tools_dir_on_sys_path_once(tmp_path):
    r = _load_from_outside(tmp_path, preinsert=False)
    assert r.returncode == 0 and r.stdout.strip() == "1", r.stderr
    r = _load_from_outside(tmp_path, preinsert=True)
    assert r.returncode == 0 and r.stdout.strip() == "1", r.stderr


def test_reach_the_script_dispatches_reach_and_the_scan_separately(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    write_rule(mem, "feedback_a.md", promoted="no", reopen_gate=NUMERIC_GATE)
    led = tmp_path / "led.jsonl"
    r = subprocess.run([sys.executable, str(SCRIPT), "reach", "--memory-dir", str(mem),
                        "--ledger", str(led)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "no completed exit1 rules selected" in r.stdout, r
    assert not led.exists()
    r = subprocess.run([sys.executable, str(SCRIPT), "--memory-dir", str(mem), "--json"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and json.loads(r.stdout)["scanned"] == 1, r


def test_reach_kill_kind_reads_each_crash_line_shape(tmp_path):
    own = tmp_path / "test_own.py"
    own.write_text("", encoding="utf-8")
    assert ps.kill_kind("", own) == "unknown"
    assert ps.kill_kind("1 failed in 0.1s", own) == "unknown"
    assert ps.kill_kind(f"{own}:3: assert 1 == 2", own) == "assertion"
    assert ps.kill_kind(f"{own}:3: ValueError: x", own) == "error"
    assert ps.kill_kind(f"{tmp_path / 'other.py'}:3: assert 1 == 2", own) == "error"


def test_reach_ledger_path_is_in_the_main_checkout():
    import vault_paths
    assert ps.reach_ledger_path(REPO_ROOT) == (
        Path(vault_paths.main_checkout(REPO_ROOT)) / ps.REACH_LEDGER)


def test_reach_load_skips_a_bad_line_and_a_missing_ledger_is_empty(tmp_path):
    assert ps.load_reach(tmp_path / "none.jsonl") == {}
    led = tmp_path / "led.jsonl"
    led.write_text("not json\n" + json.dumps({"rule": "feedback_x.md", "verdict": "proven"})
                   + "\n", encoding="utf-8")
    assert ps.load_reach(led) == {"feedback_x.md": {"rule": "feedback_x.md",
                                                    "verdict": "proven"}}


def test_reach_file_sha256_is_the_sha256_of_the_bytes(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"abc")
    assert ps.file_sha256(p) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


def test_reach_append_takes_an_exclusive_lock(tmp_path, monkeypatch):
    import fcntl
    seen = []
    monkeypatch.setattr(fcntl, "flock", lambda f, op: seen.append(op))
    ps.append_reach(tmp_path / "led.jsonl", {"rule": "feedback_x.md"})
    assert seen == [fcntl.LOCK_EX]


def _node_repo(tmp_path, body):
    (tmp_path / "test_n.py").write_text(body, encoding="utf-8")
    env = {k: v for k, v in __import__("os").environ.items() if k != "PYTEST_ADDOPTS"}
    return tmp_path, env


def test_reach_run_node_reports_a_timeout(tmp_path):
    root, env = _node_repo(tmp_path, "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    assert ps._run_node(root, "test_n.py::test_slow", env, timeout=1) == ("timeout", "")


def test_reach_run_node_a_node_that_collects_nothing_is_other(tmp_path):
    root, env = _node_repo(tmp_path, "def test_ok():\n    pass\n")
    status, out = ps._run_node(root, "test_n.py::test_absent", env)
    assert status == "other" and out


def test_reach_a_gate_missing_from_head_is_not_runnable(reach_repo):
    row = ps.measure_reach(reach_repo, "feedback_x.md", "tools/absent.py",
                           REACH_NODE.format("test_blocks_bad"),
                           scratch_parent=reach_repo.parent)
    assert row["verdict"] == "not_runnable" and "not in HEAD" in row["reason"], row


def test_reach_a_gate_that_links_out_of_the_repo_is_refused(reach_repo):
    outside = reach_repo.parent / "outside_gate.py"
    outside.write_text(REACH_GATE, encoding="utf-8")
    before = ps.file_sha256(outside)
    (reach_repo / "tools" / "linked.py").symlink_to(outside)
    _git(reach_repo, "add", "-A")
    _git(reach_repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-qm", "link")
    row = ps.measure_reach(reach_repo, "feedback_x.md", "tools/linked.py",
                           REACH_NODE.format("test_blocks_bad"),
                           scratch_parent=reach_repo.parent)
    assert row["verdict"] == "not_runnable" and "resolving links" in row["reason"], row
    assert ps.file_sha256(outside) == before


def test_reach_a_red_line_recorder_pass_is_not_runnable(reach_repo, monkeypatch):
    monkeypatch.setattr(ps, "_covered_lines", lambda *a, **k: None)
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["verdict"] == "not_runnable" and "line recorder" in row["reason"], row


def test_reach_a_gate_with_no_function_mutant_is_not_proven(reach_repo, monkeypatch):
    monkeypatch.setattr(ps, "reach_candidates", lambda src, covered: [])
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["verdict"] == "not_proven_survived", row
    assert "no function-level mutant" in row["reason"] and row["ran"] == 0


def test_reach_a_mutant_that_does_not_apply_is_not_run(reach_repo, monkeypatch):
    monkeypatch.setattr(ps, "reach_candidates",
                        lambda src, covered: [(9999, 0, "RETURN_NONE", "blocks")])
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["ran"] == 0 and row["survived"] == 0, row


def _exit1_rule(mem, name, **over):
    keys = dict(promoted="yes", exit_path="exit1", promoted_date="2026-11-28",
                reopen_gate="3rd fire", exit1_gate="tools/x.py",
                exit1_evidence="tests/scripts/test_x.py::test_x")
    keys.update(over)
    write_rule(mem, name, **keys)


def test_reach_measures_only_completed_exit1_rules(tmp_path):
    _exit1_rule(tmp_path, "feedback_a.md")
    _exit1_rule(tmp_path, "feedback_b.md", exit_path="exit2")
    _exit1_rule(tmp_path, "feedback_c.md", promoted="no")
    _exit1_rule(tmp_path, "feedback_d.md")
    assert [r[0] for r in ps.completed_exit1_rules(tmp_path)] == [
        "feedback_a.md", "feedback_d.md"]


def test_reach_main_measures_only_the_named_rules(tmp_path, monkeypatch, capsys):
    mem = tmp_path / "mem"
    mem.mkdir()
    for n in ("feedback_a.md", "feedback_b.md"):
        _exit1_rule(mem, n)
    seen = []
    monkeypatch.setattr(ps, "measure_reach", lambda root, rule, gate, node, cap=80:
                        seen.append(rule) or {"rule": rule, "verdict": "proven"})
    led = tmp_path / "led.jsonl"
    assert ps.reach_main(["--memory-dir", str(mem), "--ledger", str(led),
                          "--rule", "feedback_b.md"]) == 0
    assert seen == ["feedback_b.md"]
    capsys.readouterr()
    assert ps.reach_main(["--memory-dir", str(mem), "--ledger", str(tmp_path / "l2.jsonl"),
                          "--rule", "feedback_zzz.md"]) == 1
    assert "no completed exit1 rules selected" in capsys.readouterr().out
    assert seen == ["feedback_b.md"] and not (tmp_path / "l2.jsonl").exists()



# --------------------- reach: survivors of the 24f4db9b mutation run, and parked P1s
# S5 successor, 2026-11-29: output/analysis/112826-mutation-s5-promotion_schema-24f4db9b.json
# (200 run, 32 survived); Fable 15.F1 and Grok 16.F1 (parked 2026-11-28).

def test_reach_load_skips_rows_that_are_not_rule_objects(tmp_path):
    led = tmp_path / "led.jsonl"
    led.write_text("\n".join([json.dumps([1, 2]), json.dumps("x"), json.dumps({"verdict": "p"}),
                              json.dumps({"rule": "feedback_x.md", "verdict": "proven"})]) + "\n",
                   encoding="utf-8")
    assert ps.load_reach(led) == {"feedback_x.md": {"rule": "feedback_x.md",
                                                    "verdict": "proven"}}


def test_reach_env_drops_addopts_and_marks_the_mutated_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    env = ps._reach_env(tmp_path, "tools/gate_example.py")
    assert "PYTEST_ADDOPTS" not in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and env["MUTATION_CHECK_ACTIVE"] == "1"
    assert env["MUTATION_CHECK_TARGET"] == "tools/gate_example.py"


def test_reach_candidates_skip_a_function_the_node_never_ran():
    src = "def f(a):\n    if a:\n        return 1\n\n\ndef g(b):\n    if b:\n        return 2\n"
    cands = ps.reach_candidates(src, covered={1, 2, 3})
    assert cands and {c[3] for c in cands} == {"f"}


def test_reach_ledger_path_of_a_linked_worktree_is_in_its_main_checkout(tmp_path):
    """Fable 15.F1 (2026-11-28): the expected value must not restate the code; a linked
    worktree's .git file names <main>/.git/worktrees/<name>."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n",
                             encoding="utf-8")
    expected = main / "output" / "rule-reach" / "reach-ledger.jsonl"
    assert ps.reach_ledger_path(wt) == expected
    assert ps.reach_ledger_path(main) == expected


def test_reach_a_node_red_only_under_the_recorder_is_not_runnable(reach_repo, monkeypatch):
    """Grok 16.F1 (2026-11-28): the real _covered_lines runs; only the recorder pass fails."""
    real = ps._run_node

    def run(root, node, env, extra=None, **kw):
        if extra and "_mutation_linemap" in extra:
            return "failed", ""
        return real(root, node, env, extra, **kw)
    monkeypatch.setattr(ps, "_run_node", run)
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["verdict"] == "not_runnable" and "line recorder" in row["reason"], row


@pytest.mark.parametrize("gate", ["../escape/gate_example.py", "/tmp/gate_example.py"])
def test_reach_an_escaping_gate_is_refused_before_a_worktree_is_made(reach_repo, gate):
    row = ps.measure_reach(reach_repo, "feedback_x.md", gate,
                           REACH_NODE.format("test_blocks_bad"),
                           scratch_parent=reach_repo.parent)
    assert row["reason"].startswith("gate or test path escapes the repo: "), row
    assert "base" not in row
    assert not [p for p in reach_repo.parent.iterdir() if p.name.startswith("reach-")]


def test_reach_a_repo_where_the_scratch_worktree_cannot_be_made_is_not_runnable(tmp_path):
    root = tmp_path / "not-a-repo"
    (root / "tools").mkdir(parents=True)
    (root / "tools" / "gate_example.py").write_text(REACH_GATE, encoding="utf-8")
    scratch = tmp_path / "scratch"
    row = ps.measure_reach(root, "feedback_x.md", "tools/gate_example.py",
                           REACH_NODE.format("test_blocks_bad"), scratch_parent=scratch)
    assert row["verdict"] == "not_runnable", row
    assert row["reason"].startswith("scratch worktree not made: "), row
    assert scratch.is_dir() and not list(scratch.iterdir())


def test_reach_a_red_node_names_its_own_failure_in_the_reason(reach_repo):
    row = _reach(reach_repo, "test_is_red")
    assert row["reason"].startswith("baseline failed: "), row
    assert "1 failed" in row["reason"], row     # the tail of pytest's own report


def test_reach_a_node_red_on_the_re_printed_gate_is_not_runnable(reach_repo):
    row = _reach(reach_repo, "test_reads_the_gate_quotes")
    assert row["verdict"] == "not_runnable", row
    assert row["reason"].startswith("baseline on the re-printed gate failed: "), row
    assert row["ran"] == 0
    assert (reach_repo / "tools" / "gate_example.py").read_text(encoding="utf-8") == REACH_GATE


def test_reach_row_counts_import_time_functions_and_cleans_up(reach_repo):
    from datetime import datetime
    row = _reach(reach_repo, "test_blocks_bad")
    assert row["verdict"] == "proven", row
    assert row["coverage"] == "recorded"
    assert row["candidates"] > 0 and row["import_time_excluded"] == 0, row
    assert datetime.fromisoformat(row["measured_at"]).tzinfo is not None
    assert not Path(row["marker_dir"]).exists()


def test_reach_makes_a_missing_scratch_parent(reach_repo):
    parent = reach_repo.parent / "new" / "scratch"
    row = ps.measure_reach(reach_repo, "feedback_x.md", "tools/gate_example.py",
                           REACH_NODE.format("test_blocks_bad"), scratch_parent=parent)
    assert row["verdict"] == "proven", row
    assert parent.is_dir() and not list(parent.iterdir())


def test_reach_a_mutant_that_times_out_is_counted_as_a_timeout(reach_repo, monkeypatch):
    real = ps._run_node
    seen = {"recorder": False}

    def run(root, node, env, extra=None, **kw):
        if extra and "_mutation_linemap" in extra:
            seen["recorder"] = True
            return real(root, node, env, extra, **kw)
        if seen["recorder"]:
            return "timeout", ""
        return real(root, node, env, extra, **kw)
    monkeypatch.setattr(ps, "_run_node", run)
    row = _reach(reach_repo, "test_blocks_bad", cap=3)
    assert row["ran"] == 3 and row["timeouts"] == 3 and row["survived"] == 0, row


def test_reach_sentinel_goes_into_the_innermost_function_and_skips_module_lines(tmp_path):
    src = "X = 1\n\n\ndef outer():\n    def inner():\n        return 1\n    return inner\n"
    marker = tmp_path / "m"
    tree = ast.parse(src)
    ps._add_sentinel(tree, 6, marker)
    outer = tree.body[1]
    inner = outer.body[0]
    assert str(marker) in ast.unparse(inner.body[0])
    assert isinstance(outer.body[0], ast.FunctionDef)
    tree = ast.parse(src)
    ps._add_sentinel(tree, 1, marker)
    assert ast.unparse(tree) == ast.unparse(ast.parse(src))


def test_reach_measures_only_rules_whose_evidence_is_a_node(tmp_path):
    _exit1_rule(tmp_path, "feedback_a.md")
    _exit1_rule(tmp_path, "feedback_b.md", exit1_evidence="tests/scripts/test_x.py")
    _exit1_rule(tmp_path, "feedback_c.md", exit1_gate="")
    assert [r[0] for r in ps.completed_exit1_rules(tmp_path)] == ["feedback_a.md"]


def test_reach_main_prints_one_line_per_rule_and_a_summary(tmp_path, monkeypatch, capsys):
    mem = tmp_path / "mem"
    mem.mkdir()
    _exit1_rule(mem, "feedback_a.md")
    monkeypatch.setattr(ps, "measure_reach", lambda root, rule, gate, node, cap=80:
                        {"rule": rule, "verdict": "proven", "reason": "r", "ran": 1})
    led = tmp_path / "led.jsonl"
    assert ps.reach_main(["--memory-dir", str(mem), "--ledger", str(led)]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0] == {"rule": "feedback_a.md", "verdict": "proven", "reason": "r", "ran": 1}
    assert lines[1] == {"status": "ok", "rules": 1, "ledger": str(led),
                        "verdicts": {"proven": 1}}


def test_reach_the_gate_is_back_to_its_original_text_at_cleanup(reach_repo, monkeypatch):
    real = ps.subprocess.run
    seen = []

    def run(cmd, *a, **kw):
        if cmd[:3] == ["git", "worktree", "remove"]:
            seen.append((Path(cmd[-1]) / "tools" / "gate_example.py").read_text(encoding="utf-8"))
        return real(cmd, *a, **kw)
    monkeypatch.setattr(ps.subprocess, "run", run)
    row = _reach(reach_repo, "test_calls_but_checks_nothing_about_the_result")
    assert row["ran"] > 0 and row.get("mutant") is None, row
    assert seen == [REACH_GATE]


def test_reach_prunes_the_scratch_entry_when_remove_fails(reach_repo, monkeypatch):
    import shutil
    real = ps.subprocess.run

    def run(cmd, *a, **kw):
        if cmd[:3] == ["git", "worktree", "remove"]:
            shutil.rmtree(cmd[-1])
            return ps.subprocess.CompletedProcess(cmd, 1, "", "simulated failure")
        return real(cmd, *a, **kw)
    monkeypatch.setattr(ps.subprocess, "run", run)
    _reach(reach_repo, "test_blocks_bad")
    assert "prunable" not in _git(reach_repo, "worktree", "list", "--porcelain")


def test_exit_paths_come_from_learning_state():
    """One definition of the exit paths (swarm-120626c S1): promotion_schema imports
    learning_state.EXIT_PATHS, so `skill` (added there 2026-11-22) is valid here too, and the
    two can never drift again."""
    import learning_state
    import promotion_schema as ps
    assert ps.VALID_EXIT_PATHS is learning_state.EXIT_PATHS
    assert "skill" in ps.VALID_EXIT_PATHS
    src = Path(ps.__file__).read_text(encoding="utf-8")
    assert 'VALID_EXIT_PATHS = ("' not in src, "promotion_schema keeps its own copy"


@pytest.mark.parametrize("given", [True, False])
def test_reach_reads_the_live_rules_folder_unless_one_is_given(tmp_path, monkeypatch, capsys,
                                                               given):
    import memory_write
    live, other = tmp_path / "live", tmp_path / "other"
    monkeypatch.setattr(memory_write, "default_memory_dir", lambda: live)
    seen = []
    monkeypatch.setattr(ps, "completed_exit1_rules", lambda d: seen.append(d) or [])
    assert ps.reach_main(["--memory-dir", str(other)] if given else []) == 1
    assert seen == [other if given else live]
