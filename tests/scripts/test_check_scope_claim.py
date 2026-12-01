#!/usr/bin/env python3
"""Tests for tools/check_scope_claim.py, the Stop hook that blocks a count ratio stated in
chat ("34 of 41", "none of the 9", "17/17 pass") whose numbers nothing in the session
printed together.

Rule: feedback_name_the_scope_before_stating_the_conclusion (55 fires). The block cases
are the rule's recorded fires whose shape a text check can read, shortened and with
identity removed. The clean cases are the near misses the hook must leave alone:
ordinals, scores, targets, hypotheticals, questions, quoted text, line ranges, and the
shapes check_derived_ratio already owns. Clean and block pairs per tools/HOOK_AUTHORING.md.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "tools" / "check_scope_claim.py"


@pytest.fixture(scope="module")
def h():
    spec = importlib.util.spec_from_file_location("csc", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def _tool(text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": text}]}}


def _queued(text):
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text}}


def _asst(text):
    return {"type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def _run(final_text, tmpdir, prior=(), stop_active=False, env_extra=None):
    tpath = Path(tmpdir) / "t.jsonl"
    lines = [json.dumps(r) for r in prior] + [json.dumps(_asst(final_text))]
    tpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {"transcript_path": str(tpath), "stop_hook_active": stop_active}
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"}
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env)


# --- BLOCK: recorded fires ------------------------------------------------------------

@pytest.mark.parametrize("reply, prior, needle", [
    # a count stated from reading, never counted by a command
    ("34 of 41 entries are in backticks.", [_tool("entries listed above")], "34 of 41"),
    # the 9 was never printed
    ("None of the 9 tools is in a launchd plist.", [_tool("grep found no match")],
     "None of the 9"),
    # the output printed 14 failures; the reply said 16
    ("All 16 failures are the same import error.",
     [_tool("14 failed, 200 passed in 9.1s")], "All 16"),
    ("17/17 pass after the fix.", [_tool("passed")], "17/17"),
    ("3 out of the 12 files changed.", [_tool("diff stat follows")], "3 out of the 12"),
])
def test_an_unprinted_count_is_blocked(reply, prior, needle):
    with tempfile.TemporaryDirectory() as td:
        r = _run(reply, td, prior=prior)
    assert r.returncode == 2, r.stderr
    assert "BLOCKED check_scope_claim" in r.stderr
    assert needle in r.stderr
    assert "denominator" in r.stderr
    assert "tools/friction_log.py append check_scope_claim.py" in r.stderr
    assert "SCOPE_CLAIM_OVERRIDE=1" in r.stderr


def test_numbers_printed_in_two_different_outputs_do_not_vouch():
    """Pooling numbers across texts clears almost anything by coincidence."""
    with tempfile.TemporaryDirectory() as td:
        r = _run("34 of 41 entries are in backticks.", td,
                 prior=[_tool("34 matches"), _tool("41 rows")])
    assert r.returncode == 2 and "34 of 41" in r.stderr


def test_the_assistants_own_earlier_text_is_not_evidence():
    with tempfile.TemporaryDirectory() as td:
        r = _run("34 of 41 entries are in backticks.", td,
                 prior=[_asst("I count 34 of 41 by eye."), _user("ok")])
    assert r.returncode == 2 and "BLOCKED check_scope_claim" in r.stderr, r.stderr


# --- CLEAN: printed, or not a count claim ---------------------------------------------

@pytest.mark.parametrize("reply, prior", [
    ("Mutation: 319 of 319 killed.", [_tool("319/319 mutants killed")]),
    ("All 109 tests pass.", [_tool("109 passed in 4.2s")]),
    ("34 of 41 entries are in backticks.", [_tool("in backticks: 34\ntotal: 41")]),
    # a subagent hand-back or a cross-session message arrives as a queued command
    ("None of the 9 tools is in a plist.", [_queued("checked 9 tools, 0 in a plist")]),
    ("34 of 41 entries are in backticks.", [_user("I counted 34 of the 41")]),
])
def test_a_count_one_text_printed_passes(reply, prior):
    with tempfile.TemporaryDirectory() as td:
        r = _run(reply, td, prior=prior)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("reply", [
    "Step 7 of 22 is next.",
    "We are in round 2 of 3.",
    "Day 3 of 5 starts tomorrow.",
    "See tools/x.py:117-119 for the loop.",
    "It scored 5 out of 10 points.",
    "Do you want all 3, 1 and 2, or just 1?",
    "If 3 of 10 fail, we stop.",
    "For example, 3 of 10 might fail.",
    "The target is 30 of 40.",
    "Dates 11/19 and 11/20 are open.",
    "The line reads `34 of 41` in the log.",
    'The doc says "34 of 41 entries" there.',
    "> 34 of 41 entries are quoted from the report.",
    "```\n34 of 41\n```",
    "41 of 34 is not a count.",
    "About 93% of the corpus was never read.",   # S4, deliberately out of scope
    "No numbers in this reply at all.",
])
def test_not_a_count_claim_passes(reply, h):
    assert h.find_claims(reply) == [], reply
    with tempfile.TemporaryDirectory() as td:
        assert _run(reply, td).returncode == 0


def test_a_ratio_check_derived_ratio_owns_is_left_to_it(h):
    """'12 of 40 (30%)' is check_derived_ratio's; blocking it here too blocks one claim
    twice with two different corrections."""
    assert h.find_claims("Mutation: 12 of 40 (30%) killed.") == []


def test_each_shape_is_read(h):
    kinds = [c["kind"] for c in h.find_claims(
        "We saw 3 of 12 there. Then 5/5 pass. And none of the 9 left.")]
    assert kinds == ["n_of_m", "n_slash_m", "all_m"]


def test_thousands_separators_are_one_number(h):
    c = h.find_claims("It found 1,754 of 2,600 rows.")
    assert [x["operands"] for x in c] == [["1,754", "2,600"]]


# --- the hook's contract ----------------------------------------------------------------

def test_the_override_passes_one_turn():
    with tempfile.TemporaryDirectory() as td:
        r = _run("34 of 41 entries are in backticks.", td,
                 env_extra={"SCOPE_CLAIM_OVERRIDE": "1"})
    assert r.returncode == 0


def test_the_stop_loop_guard_passes():
    with tempfile.TemporaryDirectory() as td:
        r = _run("34 of 41 entries are in backticks.", td, stop_active=True)
    assert r.returncode == 0


def test_an_unreadable_payload_fails_open():
    r = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True,
                       text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0


def test_a_missing_transcript_passes():
    payload = {"transcript_path": "/nonexistent/t.jsonl", "stop_hook_active": False}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0


def test_attachment_texts_reads_the_four_kinds_the_harness_shows(h):
    assert h.attachment_texts(_queued("x 9")) == ["x 9"]
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "file", "content": {"type": "text", "file": {"content": "a 9"}}}}) == ["a 9"]
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "edited_text_file", "snippet": "75/85 run"}}) == ["75/85 run"]
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "read_truncation_notice", "banner": "of 532 total"}}) == ["of 532 total"]
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "hook_success", "content": "9"}}) == []
    assert h.attachment_texts(_tool("9")) == []


@pytest.mark.parametrize("reply, att", [
    # replay 2026-11-29: a Read truncation banner printed the file's line count
    ("Checked all 532 lines.", {"type": "read_truncation_notice",
                                "banner": "showing lines 1-331 of 532 total"}),
    # replay 2026-11-29: an edited file re-shown to the model held the progress line
    ("The newest line reads 75 of 85 mutants run.",
     {"type": "edited_text_file", "snippet": "mutation_check: 75/85 mutants run"}),
])
def test_a_count_printed_in_an_attachment_passes(reply, att):
    with tempfile.TemporaryDirectory() as td:
        r = _run(reply, td, prior=[{"type": "attachment", "attachment": att}])
    assert r.returncode == 0, r.stderr


# --- mutation job 2 (2026-11-29): branches no test reached ------------------------------

def test_attachment_texts_reads_a_list_prompt_as_text_blocks(h):
    rec = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": [
        {"type": "text", "text": "9 of 12"}, {"type": "image"}, "not a block"]}}
    assert h.attachment_texts(rec) == ["9 of 12", ""]


def test_attachment_texts_refuses_shapes_it_cannot_read(h):
    assert h.attachment_texts("not a record") == []
    assert h.attachment_texts({"type": "user", "attachment": {
        "type": "queued_command", "prompt": "9"}}) == []
    assert h.attachment_texts({"type": "attachment", "attachment": "9"}) == []
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "queued_command", "prompt": 9}}) == []
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "file", "content": "9"}}) == []
    assert h.attachment_texts({"type": "attachment", "attachment": {
        "type": "edited_text_file", "snippet": 9}}) == []


def test_a_list_prompt_vouches_for_a_count():
    rec = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": [
        {"type": "text", "text": "checked 9 tools, 0 in a plist"}]}}
    with tempfile.TemporaryDirectory() as td:
        r = _run("None of the 9 tools is in a plist.", td, prior=[rec])
    assert r.returncode == 0, r.stderr


def test_a_malformed_transcript_line_is_skipped_not_fatal(h, tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text("{not json\n" + json.dumps(_tool("in backticks: 34\ntotal: 41")) + "\n",
                 encoding="utf-8")
    sets = h.evidence_sets(str(t))
    assert sets == [{34.0, 41.0}]


def test_evidence_sets_of_a_missing_transcript_is_an_empty_list(h):
    assert h.evidence_sets("/nonexistent/t.jsonl") == []


def test_unsourced_returns_only_the_unvouched_claims(h):
    text = "34 of 41 entries are in backticks. Also 3 of 12 files changed."
    got = h.unsourced(text, [{34.0, 41.0}])
    assert [c["match"] for c in got] == ["3 of 12"]


def test_the_hook_imports_its_siblings_when_python_runs_isolated(tmp_path):
    """`python3 -I` leaves the script's directory off sys.path; the hook's own insert is
    what lets it import its siblings and still block (orchestration.md -I precedent)."""
    tpath = Path(tmp_path) / "t.jsonl"
    tpath.write_text(json.dumps(_asst("34 of 41 passed.")) + "\n", encoding="utf-8")
    payload = {"transcript_path": str(tpath), "stop_hook_active": False}
    r = subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, cwd="/",
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2, r.stderr
    assert "BLOCKED check_scope_claim" in r.stderr


def test_a_ratio_check_derived_ratio_drops_on_its_second_strip_is_still_judged(tmp_path):
    """Fable r3 F1: strip_noise is not idempotent (QUOTED_RE caps a quoted span at 400
    characters; removing an inner "..." brings an outer curly span under the cap), so
    find_derived's own strip can return a match that is not in the text the hook stripped.
    That match must own no span; the bare count is still unsourced and blocked."""
    text = "34 of 41“" + "a" * 398 + "\"xyz\"” (83%)"
    r = _run(text, tmp_path)
    assert r.returncode == 2, r.stderr
    assert "BLOCKED check_scope_claim" in r.stderr
