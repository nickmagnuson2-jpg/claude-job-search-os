"""Tests for tools/decision_write.py, the question queue (run manifest part 1).

Generic fixtures only (public repo). Each test names the threat it pins (T<n>, from
output/question-queue-1106/110626-spec-threat-model.md).
"""
import contextlib
import json
import os
import re
import sys
import threading
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import decision_write as dw  # noqa: E402

SENTINEL = "SENTINEL-PREDICTION-REASON"
# Rule 8 fields, required on every add since Build M (tests/scripts/test_decision_lean.py).
LEAN = ["--lean", "a: the default", "--rests-on", "data/workstreams/alpha-work.md:1",
        "--if-nothing", "the owner waits", "--group", "policy"]

BOARD = """# Sessions board

| Session | Owns now | Worktree | Status | Waiting on Nick? | Workstreams |
|---|---|---|---|---|---|
| **org** (job-search-zz) | landing order | none | ok | No | - |
| **aa** | a branch | wt | ok | No | alpha-work |
| **bb** [123abc] | b branch | wt | ok | No | beta-work, gamma-work |
| **cc** | c branch | wt | ok | No | gamma-work |
"""


@pytest.fixture
def main(tmp_path):
    """A fake main checkout: .git directory, three workstreams plus the organizer's, a board."""
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True)
    for name in ("alpha-work", "beta-work", "gamma-work", "delta-work", "overnight-swarm"):
        (ws / f"{name}.md").write_text(f"# Workstream: {name}\n", encoding="utf-8")
    board = root / "output" / "overnight-merge-back"
    board.mkdir(parents=True)
    (board / "SESSIONS.md").write_text(BOARD, encoding="utf-8")
    brief(root, "swarm-010120", "org", "2020-01-01T00:00-08:00")
    return root


@pytest.fixture
def worktree(tmp_path, main):
    """A linked worktree of `main`: its .git is a FILE pointing at main/.git/worktrees/x."""
    (main / ".git" / "worktrees" / "x").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'x'}\n", encoding="utf-8")
    return wt


def run(root, *argv, capsys=None):
    """Run the CLI in-process; return (exit code, parsed stdout JSON or None, raw out, raw err)."""
    code = dw.main(["--repo-root", str(root), *argv])
    out, err = capsys.readouterr() if capsys else ("", "")
    try:
        data = json.loads(out) if out.strip() else None
    except ValueError:
        data = None
    return code, data, out, err


def add(root, capsys, *extra, owner="alpha-work", cls="scope", question="Ship part one first?",
        predict="a", reason=SENTINEL):
    # A blind class takes no lean (BLIND_CLASSES, tests/scripts/test_decision_ladder.py).
    lean = LEAN[2:] if cls in dw.BLIND_CLASSES else LEAN
    args = ["add", "--owner", owner, "--class", cls, "--question", question,
            "--option", "a: ship it now", "--option", "b: wait for part two",
            "--acts", "the owner cuts the branch", "--predict", predict, "--predict-reason", reason,
            *lean, *extra]
    return run(root, *args, capsys=capsys)


def rule(root, owner, line):
    p = root / "data" / "workstreams" / f"{owner}.md"
    p.write_text(p.read_text(encoding="utf-8") + "\n## 2026-01-05 | a ruling\n\n" + line + "\n",
                 encoding="utf-8")
    return p


def events(root):
    p = root / "data" / "run-manifest" / "questions.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ------------------------------------------------------------------ add: fields and refusals

def test_add_allocates_sequential_ids_and_prints_the_public_view(main, capsys):
    code, data, out, _ = add(main, capsys)
    assert code == 0 and data["status"] == "ok" and data["question"]["id"] == "Q1"
    code, data, _, _ = add(main, capsys, question="A second question?")
    assert data["question"]["id"] == "Q2"
    assert SENTINEL not in out and "predict" not in out


def test_T1_owner_is_required(main, capsys):
    with pytest.raises(SystemExit):
        dw.main(["--repo-root", str(main), "add", "--class", "scope", "--question", "q",
                 "--option", "a: x", "--option", "b: y", "--acts", "z", "--predict", "a",
                 "--predict-reason", "r", *LEAN])


def test_T2_owner_must_be_a_workstream_file_or_org(main, capsys):
    code, data, _, _ = add(main, capsys, owner="no-such-work")
    assert code == 1 and data["code"] == "unknown_owner"
    code, data, _, _ = add(main, capsys, owner="aa")       # a session name, not a workstream
    assert code == 1 and data["code"] == "unknown_owner"
    code, data, _, _ = add(main, capsys, owner="org")
    assert code == 0 and data["question"]["owner"] == "org"


def test_class_must_be_codified(main, capsys):
    code, data, _, _ = add(main, capsys, cls="landing-odrer")
    assert code == 1 and data["code"] == "unknown_class"
    assert set(dw.CLASSES) == {"spend", "live-data-write", "guarded-edit", "push", "waiver", "scope",
                               "design-shape", "order", "assignment", "workstream-status",
                               "finding-rule", "fact-check", "round-cap"}


@pytest.mark.parametrize("cls,kind", [("live-data-write", "big"), ("guarded-edit", "big"),
                                      ("push", "big"), ("waiver", "big"), ("scope", "design"),
                                      ("design-shape", "design"), ("order", "design"),
                                      ("assignment", "design"), ("workstream-status", "design"),
                                      ("finding-rule", "design"), ("fact-check", "design"),
                                      ("round-cap", "design")])
def test_kind_comes_from_the_class(main, capsys, cls, kind):
    code, data, _, _ = add(main, capsys, cls=cls)
    assert code == 0 and data["question"]["kind"] == kind


@pytest.mark.parametrize("extra,kind", [(["--usd", "0.40"], "design"), (["--usd", "4.99"], "design"),
                                        (["--usd", "5"], "big"), (["--usd", "250"], "big"),
                                        (["--usd", "unknown"], "big"),
                                        (["--usd", "1", "--commitment"], "big")])
def test_spend_is_big_from_five_dollars_unknown_or_a_commitment(main, capsys, extra, kind):
    code, data, _, _ = add(main, capsys, *extra, cls="spend")
    assert code == 0 and data["question"]["kind"] == kind


def test_spend_needs_a_usd_figure_and_rejects_a_bad_one(main, capsys):
    code, data, _, _ = add(main, capsys, cls="spend")
    assert code == 1 and data["code"] == "usd_required"
    code, data, _, _ = add(main, capsys, "--usd", "lots", cls="spend")
    assert code == 1 and data["code"] == "bad_usd"
    code, data, _, _ = add(main, capsys, "--usd", "-1", cls="spend")
    assert code == 1 and data["code"] == "bad_usd"
    code, data, _, _ = add(main, capsys, "--usd", "3")           # usd on a non-spend class
    assert code == 1 and data["code"] == "usd_not_spend"


def test_options_need_two_distinct_labelled_choices(main, capsys):
    base = ["add", "--owner", "alpha-work", "--class", "scope", "--question", "q", "--acts", "z",
            "--predict", "a", "--predict-reason", "r", *LEAN]
    code, data, _, _ = run(main, *base, "--option", "a: only one", capsys=capsys)
    assert code == 1 and data["code"] == "too_few_options"
    code, data, _, _ = run(main, *base, "--option", "a: x", "--option", "a: y", capsys=capsys)
    assert code == 1 and data["code"] == "duplicate_option"
    code, data, _, _ = run(main, *base, "--option", "a: x", "--option", "no label", capsys=capsys)
    assert code == 1 and data["code"] == "bad_option"


@pytest.mark.parametrize("field", ["question", "acts", "reason"])
def test_blank_text_is_refused(main, capsys, field):
    kw = {"question": "q?", "reason": "r"}
    extra = []
    if field == "question":
        kw["question"] = "   "
    elif field == "reason":
        kw["reason"] = "  "
    code, data, _, _ = add(main, capsys, *extra, **kw) if field != "acts" else run(
        main, "add", "--owner", "alpha-work", "--class", "scope", "--question", "q?",
        "--option", "a: x", "--option", "b: y", "--acts", " ", "--predict", "a",
        "--predict-reason", "r", *LEAN, capsys=capsys)
    assert code == 1 and data["code"] == "blank_field"


def test_prediction_must_be_one_of_the_options(main, capsys):
    code, data, _, _ = add(main, capsys, predict="c")
    assert code == 1 and data["code"] == "bad_prediction"


def test_T12_identical_open_question_for_the_same_owner_is_refused(main, capsys):
    add(main, capsys, question="Ship part one first?")
    code, data, _, _ = add(main, capsys, question="  ship PART one   first? ")
    assert code == 1 and data["code"] == "duplicate_question" and data["existing"] == "Q1"
    code, _, _, _ = add(main, capsys, owner="beta-work", question="Ship part one first?")
    assert code == 0                                               # another owner may ask it


def test_T9_times_come_from_the_clock_with_no_flag(main, capsys, monkeypatch):
    monkeypatch.setattr(dw, "now", lambda: "2026-01-05T10:00:00+00:00")
    add(main, capsys)
    assert events(main)[0]["at"] == "2026-01-05T10:00:00+00:00"
    with pytest.raises(SystemExit):
        dw.main(["--repo-root", str(main), "add", "--at", "2020-01-01"])


def test_dry_run_writes_nothing(main, capsys):
    code, data, out, _ = add(main, capsys, "--dry-run")
    assert code == 0 and data["dry_run"] is True and SENTINEL not in out
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()
    assert not (main / "data" / "run-manifest" / "predictions.jsonl").exists()


# ------------------------------------------------------------------ T15: the prediction stays hidden

def test_T15_no_command_shows_the_prediction_while_open(main, capsys):
    outs = [add(main, capsys)[2], add(main, capsys, "--dry-run", question="other?")[2]]
    for argv in (["list"], ["list", "--json"], ["list", "--owner", "alpha-work"], ["check"],
                 ["takeover", "--org", "org"], ["resolve", "Q1"], ["resolve", "Q9"]):
        code, _, out, err = run(main, *argv, capsys=capsys)
        outs += [out, err]
    for text in outs:
        assert SENTINEL not in text
    pred = json.loads((main / "data" / "run-manifest" / "predictions.jsonl").read_text().splitlines()[0])
    assert pred["reason"] == SENTINEL and pred["option"] == "a" and pred["blind"] is True


def test_T15_listing_never_opens_the_predictions_file(main, capsys, monkeypatch):
    add(main, capsys)
    real = Path.read_text

    def guarded(self, *a, **k):
        assert self.name != "predictions.jsonl", "printing code opened the predictions file"
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", guarded)
    for argv in (["list"], ["list", "--json"], ["takeover", "--org", "org"]):
        assert run(main, *argv, capsys=capsys)[0] == 0


def test_resolve_reveals_the_prediction_and_the_outcome(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: part two is close | window: aa")
    code, data, out, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["outcome"] == "correction"
    assert data["prediction"] == {"option": "a", "reason": SENTINEL}
    assert data["ruling"]["option"] == "b" and data["ruling"]["reason"] == "part two is close"


# ------------------------------------------------------------------ outcomes (D6)

def test_same_option_needs_a_declared_reason_comparison(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "reason_comparison_required"
    assert dw.open_questions(dw.load_events(dw.paths(main)["questions"]))   # still open
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0 and data["outcome"] == "agree"


def test_new_reason_is_an_amendment(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: other grounds | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--new-reason", capsys=capsys)
    assert code == 0 and data["outcome"] == "amendment"
    assert events(main)[-1]["outcome"] == "amendment"


def test_reason_flags_are_refused_on_a_correction(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: no | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] == "reason_flag_on_correction"


# ------------------------------------------------------------------ T5, T6: the ruling block

@pytest.mark.parametrize("line", [
    "",                                                         # no ruling at all
    "Q1 waiting for Nick",                                      # a placeholder
    "supersedes RULING Q1 | option: a | reason: x | window: aa",  # not at line start
    "RULING Q12 | option: a | reason: x | window: aa",          # another id
    "RULING Q1 | option: c | reason: x | window: aa",           # not an option
    "RULING Q1 | option: a | reason:   | window: aa",           # blank reason
    "RULING Q1 | option: a | reason: x | window:  ",            # blank window
    "RULING Q1 | option: a | reason: x",                        # no window
])
def test_T5_resolve_needs_one_valid_ruling_line(main, capsys, line):
    add(main, capsys)
    rule(main, "alpha-work", line)
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] in ("no_ruling", "bad_ruling")
    assert [e["type"] for e in events(main)] == ["asked"]


def test_T5_two_ruling_lines_are_refused(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: x | window: aa")
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: y | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "ambiguous_ruling"


def test_T6_only_the_owners_file_is_read(main, capsys):
    add(main, capsys)
    rule(main, "beta-work", "RULING Q1 | option: b | reason: x | window: bb")
    rule(main, "overnight-swarm", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "no_ruling"


def test_org_rulings_live_in_overnight_swarm(main, capsys):
    add(main, capsys, owner="org", cls="order")
    rule(main, "overnight-swarm", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["ruling"]["file"].endswith("data/workstreams/overnight-swarm.md")


# ------------------------------------------------------------------ the organizer's file is renamed
# overnight-swarm -> orchestration (Nick, 2026-11-16). The code ships before the data file moves,
# so both states must work, and both files at once must refuse: two org files would let rulings
# split between them.

def move_org_file(main):
    ws = main / "data" / "workstreams"
    (ws / "overnight-swarm.md").rename(ws / "orchestration.md")


def test_org_rulings_live_in_orchestration_after_the_move(main, capsys):
    move_org_file(main)
    add(main, capsys, owner="org", cls="order")
    rule(main, "orchestration", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["ruling"]["file"].endswith("data/workstreams/orchestration.md")


def test_question_asked_before_the_move_resolves_after_it(main, capsys):
    add(main, capsys, owner="org", cls="order")
    move_org_file(main)
    rule(main, "orchestration", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["ruling"]["file"].endswith("data/workstreams/orchestration.md")


@pytest.mark.parametrize("alias", ["overnight-swarm", "orchestration"])
@pytest.mark.parametrize("moved", [False, True])
def test_either_name_as_owner_reads_the_one_org_file(main, capsys, alias, moved):
    if moved:
        move_org_file(main)
    code, _, _, _ = add(main, capsys, owner=alias, cls="order")
    assert code == 0
    live = "orchestration" if moved else "overnight-swarm"
    rule(main, live, "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["ruling"]["file"].endswith(f"data/workstreams/{live}.md")


@pytest.mark.parametrize("alias", ["overnight-swarm", "orchestration"])
def test_either_name_as_owner_is_recorded_and_routed_as_org(main, capsys, alias):
    """The board routes the organizer by its org row, never by a workstream column, so an alias
    owner kept as typed would show UNROUTED. It is stored as org."""
    code, data, _, _ = add(main, capsys, owner=alias, cls="order")
    assert code == 0 and data["question"]["owner"] == "org"
    assert events(main)[0]["owner"] == "org"
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert code == 0 and [q["route"] for q in data["open"]] == ["org"]


@pytest.mark.parametrize("asked_as", ["org", "overnight-swarm", "orchestration"])
@pytest.mark.parametrize("listed_as", ["org", "overnight-swarm", "orchestration"])
def test_list_owner_filter_accepts_any_organizer_name(main, capsys, asked_as, listed_as):
    """add stores every organizer name as org, so list --owner must canonicalize too (Grok r1 F3)."""
    add(main, capsys, owner=asked_as, cls="order")
    code, data, _, _ = run(main, "list", "--json", "--owner", listed_as, capsys=capsys)
    assert code == 0 and [q["id"] for q in data["open"]] == ["Q1"]


def test_both_org_files_refuse_resolve(main, capsys):
    add(main, capsys, owner="org", cls="order")
    ws = main / "data" / "workstreams"
    (ws / "orchestration.md").write_text("# Workstream: orchestration\n", encoding="utf-8")
    rule(main, "overnight-swarm", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "org_file_split"
    assert [e["type"] for e in events(main)] == ["asked"]


@pytest.mark.parametrize("owner", ["org", "overnight-swarm", "orchestration"])
def test_both_org_files_refuse_add(main, capsys, owner):
    ws = main / "data" / "workstreams"
    (ws / "orchestration.md").write_text("# Workstream: orchestration\n", encoding="utf-8")
    code, data, _, _ = add(main, capsys, owner=owner, cls="order")
    assert code == 1 and data["code"] == "org_file_split"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists() or events(main) == []


def test_other_owners_are_unaffected_by_the_split(main, capsys):
    ws = main / "data" / "workstreams"
    (ws / "orchestration.md").write_text("# Workstream: orchestration\n", encoding="utf-8")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    assert run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)[0] == 0


def resolve_org_before_the_move(main, capsys):
    add(main, capsys, owner="org", cls="order")
    rule(main, "overnight-swarm", "RULING Q1 | option: b | reason: x | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0 and data["ruling"]["file"].endswith("overnight-swarm.md")


def test_check_follows_a_sealed_ruling_across_the_move(main, capsys):
    """A resolved event seals the file path it read; the move must not read as a broken ruling."""
    resolve_org_before_the_move(main, capsys)
    move_org_file(main)
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 0 and data["problems"] == []


def test_check_still_sees_an_edited_ruling_after_the_move(main, capsys):
    resolve_org_before_the_move(main, capsys)
    move_org_file(main)
    f = main / "data" / "workstreams" / "orchestration.md"
    f.write_text(f.read_text(encoding="utf-8").replace("option: b", "option: a"), encoding="utf-8")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("Q1: ruling line changed" in x for x in data["problems"])


def test_check_refuses_both_org_files(main, capsys):
    resolve_org_before_the_move(main, capsys)
    (main / "data" / "workstreams" / "orchestration.md").write_text("# o\n", encoding="utf-8")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and data["code"] == "org_file_split"


@pytest.mark.parametrize("queue", ["empty", "open_org_question", "non_org_resolution"])
def test_check_refuses_both_org_files_whatever_the_queue_holds(main, capsys, queue):
    """The split is refused up front, not only while validating an org resolution (Codex r1 F1)."""
    if queue == "open_org_question":
        add(main, capsys, owner="org", cls="order")
    elif queue == "non_org_resolution":
        add(main, capsys)
        rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
        assert run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)[0] == 0
    (main / "data" / "workstreams" / "orchestration.md").write_text("# o\n", encoding="utf-8")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and data["code"] == "org_file_split"


def test_resolve_refuses_unknown_and_already_resolved(main, capsys):
    code, data, _, _ = run(main, "resolve", "Q4", capsys=capsys)
    assert code == 1 and data["code"] == "unknown_question"
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    assert run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)[0] == 0
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "already_resolved"


def test_resolved_questions_leave_the_open_list(main, capsys):
    add(main, capsys)
    add(main, capsys, question="Second?")
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert [q["id"] for q in data["open"]] == ["Q2"]
    code, _, _, _ = add(main, capsys)                     # the same text may be asked again
    assert code == 0


# ------------------------------------------------------------------ T17: big items are never approvals

def test_T17_a_big_item_is_routed_and_never_recorded_as_an_approval(main, capsys):
    add(main, capsys, cls="push")
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: ok | window: aa")
    code, data, out, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0 and data["approval"] == "none"
    assert "not an approval" in data["summary"]
    assert events(main)[-1]["approval"] == "none"


def test_design_items_carry_no_approval_field_either(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert [e for e in events(main) if e["type"] == "resolved"][-1]["approval"] == "none"


def test_approval_payload_is_the_v2_signing_seam(main, capsys):
    add(main, capsys, cls="push")
    q = dw.open_questions(dw.load_events(dw.paths(main)["questions"]))["Q1"]
    ruling = {"option": "a", "window": "aa"}
    payload = dw.approval_payload(q, ruling)
    assert json.loads(payload) == {"namespace": "decision-approval", "question_hash": q["question_hash"],
                                   "option": "a", "owner": "alpha-work", "window": "aa"}
    assert payload == dw.approval_payload(dict(q), dict(ruling))   # deterministic bytes
    assert dw.SIGNING_NAMESPACE == "decision-approval"
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: ok | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    ev = events(main)[-1]
    assert ev["payload_hash"] == dw.sha(payload) and ev["signature"] is None


# ------------------------------------------------------------------ T11: routing from the Owner row
# (Q53, 2026-11-28: was the sessions board; the board fixture stays in place to show it is ignored)

def test_T11_routing_is_one_row_or_unrouted(main, capsys):
    set_owner(main, "alpha-work", "aa")
    set_owner(main, "beta-work", "bb")
    set_owner(main, "gamma-work", "bb", "cc")                     # two Owner rows
    add(main, capsys, owner="alpha-work", question="q1?")
    add(main, capsys, owner="beta-work", question="q2?")
    add(main, capsys, owner="gamma-work", question="q3?")
    add(main, capsys, owner="delta-work", question="q4?")          # no Owner row
    add(main, capsys, owner="org", question="q5?", cls="order")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    route = {q["id"]: q["route"] for q in data["open"]}
    assert route == {"Q1": "aa", "Q2": "bb", "Q3": "UNROUTED: gamma-work has more than one Owner row",
                     "Q4": "UNROUTED: delta-work has no Owner row", "Q5": "org"}


def test_a_missing_workstreams_folder_leaves_everything_unrouted(main, capsys):
    add(main, capsys)
    import shutil
    shutil.rmtree(main / "data" / "workstreams")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"].startswith("UNROUTED")
    assert data["routing"] == "missing: no data/workstreams folder"


def test_list_text_says_where_to_answer_and_flags_big_items(main, capsys):
    set_owner(main, "alpha-work", "aa")
    add(main, capsys, cls="push", question="Push it?")
    add(main, capsys, owner="delta-work", question="Other?")
    code, _, out, _ = run(main, "list", capsys=capsys)
    assert "answer in aa's window only (big: push)" in out
    assert "UNROUTED" in out and out.index("UNROUTED") < out.index("aa's window")


def test_list_filters_by_owner(main, capsys):
    add(main, capsys, owner="alpha-work", question="one?")
    add(main, capsys, owner="beta-work", question="two?")
    code, data, _, _ = run(main, "list", "--json", "--owner", "beta-work", capsys=capsys)
    assert [q["owner"] for q in data["open"]] == ["beta-work"]


# ------------------------------------------------------------------ T10: organizer handover

def test_T10_takeover_checks_the_brief_records_the_step_and_shows_org_work(main, capsys):
    set_owner(main, "alpha-work", "aa")
    add(main, capsys, owner="org", cls="order", question="Land which first?")
    add(main, capsys, owner="delta-work", question="Unrouted one?")
    add(main, capsys, owner="alpha-work", question="Not org's?")
    code, data, _, _ = run(main, "takeover", "--org", "org", capsys=capsys)
    assert code == 0 and [q["id"] for q in data["org_questions"]] == ["Q1"]
    assert [q["id"] for q in data["unrouted"]] == ["Q2"]
    assert events(main)[-1]["type"] == "takeover" and events(main)[-1]["org"] == "org"


def test_takeover_refuses_a_session_the_brief_does_not_name_as_org(main, capsys):
    code, data, _, _ = run(main, "takeover", "--org", "aa", capsys=capsys)
    assert code == 1 and data["code"] == "brief_disagrees"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


# ------------------------------------------------------------------ T7, T24: paths

def test_T7_a_worktree_reads_and_writes_the_main_checkout(main, worktree, capsys):
    code, data, _, _ = add(worktree, capsys)
    assert code == 0
    assert (main / "data" / "run-manifest" / "questions.jsonl").exists()
    assert not (worktree / "data").exists()


def test_T7_a_root_that_is_no_checkout_is_refused(tmp_path, capsys):
    code, data, _, _ = run(tmp_path, "list", capsys=capsys)
    assert code == 1 and data["code"] == "no_main_checkout"


def test_T7_a_worktree_whose_main_is_gone_is_refused(tmp_path, capsys):
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {tmp_path / 'gone' / '.git' / 'worktrees' / 'x'}\n")
    code, data, _, _ = run(wt, "list", capsys=capsys)
    assert code == 1 and data["code"] == "no_main_checkout"


def test_T24_a_symlinked_owner_file_is_refused(main, tmp_path, capsys):
    outside = tmp_path / "elsewhere.md"
    outside.write_text("RULING Q1 | option: b | reason: x | window: aa\n")
    target = main / "data" / "workstreams" / "alpha-work.md"
    add(main, capsys)
    target.unlink()
    target.symlink_to(outside)
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "owner_file_outside"


# ------------------------------------------------------------------ T8: concurrency and corrupt files

def test_T8_concurrent_adds_get_unique_ids(main):
    errors = []

    def one(i):
        try:
            dw.main(["--repo-root", str(main), "add", "--owner", "alpha-work", "--class",
                     "scope", "--question", f"question {i}?", "--option", "a: x",
                     "--option", "b: y", "--acts", "z", "--predict", "a",
                     "--predict-reason", "r", *LEAN])
        except Exception as e:                       # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(8)]
    # sys.stdout is process-wide: redirect it once around every thread, never per thread
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        [t.start() for t in threads]
        [t.join() for t in threads]
    assert not errors
    ids = [e["id"] for e in events(main)]
    assert sorted(ids, key=lambda s: int(s[1:])) == [f"Q{n}" for n in range(1, 9)]
    preds = (main / "data" / "run-manifest" / "predictions.jsonl").read_text().splitlines()
    assert sorted(json.loads(p)["id"] for p in preds) == sorted(ids)


def test_T8_an_unreadable_line_makes_every_command_refuse(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text(p.read_text() + "{not json\n")
    for argv in (["list"], ["resolve", "Q1"], ["takeover", "--org", "org"]):
        code, data, _, _ = run(main, *argv, capsys=capsys)
        assert code == 1 and data["code"] == "corrupt_queue"
    code, data, _, _ = add(main, capsys, question="new?")
    assert code == 1 and data["code"] == "corrupt_queue"


# ------------------------------------------------------------------ T22, T23, T16: check

def test_check_is_clean_on_a_healthy_queue(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    add(main, capsys, question="still open?")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 0 and data["problems"] == []


def test_T22_an_edited_question_is_refused_at_resolve_and_reported(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text(p.read_text().replace("Ship part one first?", "Ship everything?"))
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "question_changed"
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("Q1" in x and "changed" in x for x in data["problems"])


def test_T23_a_ruling_line_edited_after_resolve_is_reported(main, capsys):
    add(main, capsys)
    f = rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    f.write_text(f.read_text().replace("option: b", "option: a"))
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("Q1" in x and "ruling" in x for x in data["problems"])


def test_T16_a_missing_or_changed_prediction_is_reported(main, capsys):
    add(main, capsys)
    add(main, capsys, question="two?")
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    lines = p.read_text().splitlines()
    p.write_text(lines[0].replace('"option": "a"', '"option": "b"') + "\n")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1
    assert any("Q1" in x and "prediction" in x for x in data["problems"])
    assert any("Q2" in x and "prediction" in x for x in data["problems"])


def test_check_reports_duplicate_ids(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text(p.read_text() * 2)
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("duplicate" in x for x in data["problems"])


def test_check_reports_an_unreadable_line(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text(p.read_text() + "{oops\n")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("line" in x for x in data["problems"])


def test_resolve_refuses_when_the_prediction_is_missing(main, capsys):
    add(main, capsys)
    (main / "data" / "run-manifest" / "predictions.jsonl").write_text("")
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "prediction_missing"


def test_question_hash_covers_every_bound_field():
    q = {"id": "Q1", "owner": "alpha-work", "class": "scope", "question": "x?",
         "options": ["a: 1", "b: 2"], "acts": "y", "usd": None}
    base = dw.question_hash(q)
    for key, val in (("id", "Q2"), ("owner", "beta-work"), ("class", "order"), ("question", "z?"),
                     ("options", ["a: 1", "b: 3"]), ("acts", "w"), ("usd", 1.0)):
        assert dw.question_hash(dict(q, **{key: val})) != base, key


# ------------------------------------------------------------------ mutation round 1 additions

def test_the_script_runs_from_any_directory(main, tmp_path):
    """Run as a script, from outside tools/: the import path and the __main__ guard both work."""
    import subprocess
    r = subprocess.run([sys.executable, str(TOOLS / "decision_write.py"), "--repo-root", str(main),
                        "list", "--json"], capture_output=True, text=True, cwd=str(tmp_path),
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["status"] == "ok"


def test_event_times_are_real_iso_timestamps(main, capsys):
    from datetime import datetime
    add(main, capsys)
    assert datetime.fromisoformat(events(main)[0]["at"]).tzinfo is not None


def test_blank_lines_in_the_queue_are_ignored(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text("\n" + p.read_text() + "\n   \n")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert code == 0 and [q["id"] for q in data["open"]] == ["Q1"]


def test_check_names_each_bad_line_once(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "questions.jsonl"
    p.write_text("{oops\n" + p.read_text() + "[1, 2]\n")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1
    assert data["problems"] == ["questions.jsonl line 1: not JSON", "questions.jsonl line 3: not an object"]


# The read_board parser tests (BOARD_EDGES, CLEAN_EDGES, jagged rows, a second table, no
# separator, an unreadable board) were removed with read_board (Q53, 2026-11-28): routing reads
# the Owner row, and its unrouted cases are the Q53 tests at the end of this file.


def test_list_text_prints_each_option_and_a_count(main, capsys):
    add(main, capsys)
    code, _, out, _ = run(main, "list", capsys=capsys)
    assert "    a: ship it now\n    b: wait for part two\n" in out
    assert out.rstrip().endswith("routing: ok: each workstream's Owner row in data/workstreams\n"
                                 "scope: open questions in data/run-manifest/questions.jsonl"
                                 " | population 1 | included 1 | excluded: none")


def test_list_text_states_how_many_the_owner_filter_left_out(main, capsys):
    add(main, capsys, owner="alpha-work", question="one?")
    add(main, capsys, owner="beta-work", question="two?")
    add(main, capsys, owner="beta-work", question="three?")
    code, _, out, _ = run(main, "list", "--owner", "alpha-work", capsys=capsys)
    assert out.rstrip().endswith("population 3 | included 1 | excluded: owner is not alpha-work 2")


def test_resolving_a_later_question_finds_its_own_prediction(main, capsys):
    add(main, capsys)
    add(main, capsys, question="Second?", predict="b", reason="second reason")
    rule(main, "alpha-work", "RULING Q2 | option: b | reason: yes | window: aa")
    code, data, _, _ = run(main, "resolve", "Q2", "--same-reason", capsys=capsys)
    assert code == 0 and data["prediction"] == {"option": "b", "reason": "second reason"}
    assert data["outcome"] == "agree"


def test_a_prediction_edited_before_resolve_is_refused(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    p.write_text(p.read_text().replace('"option": "a"', '"option": "b"'))
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] == "prediction_changed"


def test_routes_come_only_from_routing(main, capsys, monkeypatch):
    """The seam (org relay 2026-11-07): ownership is read in ONE place. With routing() replaced
    and the Owner-row reader broken, list still works and shows only routing()'s answers."""
    add(main, capsys)
    add(main, capsys, owner="org", cls="order", question="Order?")
    monkeypatch.setattr(dw, "routing", lambda p: ((lambda owner: f"via-seam:{owner}"), "seam"))
    monkeypatch.setattr(dw, "owner_row_route",
                        lambda p, owner: (_ for _ in ()).throw(AssertionError("bypass")))
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert code == 0 and data["routing"] == "seam"
    assert {q["route"] for q in data["open"]} == {"via-seam:alpha-work", "via-seam:org"}
    code, data, _, _ = run(main, "takeover", "--org", "org", capsys=capsys)
    assert code == 0 and data["org_questions"][0]["route"] == "via-seam:org"



# ------------------------------------------------------------------ resolve_main contract (shared with
# workstream-backlog-1107, which imports it; agreed with ee 2026-11-07)

def test_resolve_main_contract(main, worktree, tmp_path):
    assert dw.resolve_main(main) == main.resolve() and isinstance(dw.resolve_main(str(main)), Path)
    assert dw.resolve_main(worktree) == main.resolve() and dw.resolve_main(main).is_absolute()
    bad = [tmp_path / "plain"]
    bad[0].mkdir()
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / ".git").write_text(f"gitdir: {main / '.git' / 'modules' / 'x'}\n")     # a submodule
    bad.append(sub)
    gone = tmp_path / "gone"
    gone.mkdir()
    (gone / ".git").write_text(f"gitdir: {tmp_path / 'nowhere' / '.git' / 'worktrees' / 'x'}\n")
    bad.append(gone)
    for root in bad:
        with pytest.raises(dw.Refusal) as e:
            dw.resolve_main(root)
        assert isinstance(e.value, Exception)
        assert e.value.code == "no_main_checkout" and str(root) in e.value.message and e.value.extra == {}



# ------------------------------------------------------------------ code review r1 fixes (Codex F2-F4)

def edit_event(root, n, **changes):
    p = root / "data" / "run-manifest" / "questions.jsonl"
    lines = p.read_text().splitlines()
    ev = json.loads(lines[n])
    ev.update(changes)
    lines[n] = json.dumps(ev)
    p.write_text("\n".join(lines) + "\n")


@pytest.mark.parametrize("n,change", [(0, {"kind": "design"}), (0, {"at": "2020-01-01T00:00:00+00:00"}),
                                      (0, {"by": "someone"}), (1, {"approval": "approved"}),
                                      (1, {"signature": "forged"}), (1, {"outcome": "agree"}),
                                      (1, {"window": "zz"})])
def test_check_sees_any_edit_to_any_event_field(main, capsys, n, change):
    add(main, capsys, cls="push")
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert run(main, "check", capsys=capsys)[0] == 0
    edit_event(main, n, **change)
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and any("record edited outside the tool" in x for x in data["problems"])


@pytest.mark.parametrize("field,val", [("at", "2020-01-01T00:00:00+00:00"), ("blind", False)])
def test_check_sees_an_edit_to_any_prediction_field(main, capsys, field, val):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    pred = json.loads(p.read_text())
    pred[field] = val
    p.write_text(json.dumps(pred) + "\n")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and data["problems"] == ["Q1: prediction changed after it was made"]


def test_an_orphan_prediction_id_is_never_reused_and_is_reported(main, capsys):
    """An add interrupted between its two appends leaves a prediction with no question."""
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"id": "Q1", "option": "a", "reason": "r"}) + "\n")
    code, data, _, _ = add(main, capsys)
    assert code == 0 and data["question"]["id"] == "Q2"
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and data["problems"] == ["Q1: prediction with no question (an interrupted add)"]


def test_a_duplicate_prediction_is_refused_and_reported(main, capsys):
    add(main, capsys)
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    p.write_text(p.read_text() * 2)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 1 and data["code"] == "prediction_duplicate"
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 1 and data["problems"] == ["Q1: duplicate prediction"]


def test_the_window_is_recorded_beside_the_route_and_never_enforced(main, capsys):
    """Codex code r1 F1 rejected: requiring window == route would make a typed name evidence again."""
    set_owner(main, "alpha-work", "aa")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: relayed | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "a test correction", capsys=capsys)
    assert code == 0
    ev = [e for e in events(main) if e["type"] == "resolved"][-1]
    assert ev["window"] == "org" and ev["route_at_resolve"] == "aa" and ev["approval"] == "none"


def test_ids_skip_anything_that_is_not_a_q_number(main, capsys):
    p = main / "data" / "run-manifest" / "predictions.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"id": "X9"}) + "\n" + json.dumps({"id": None}) + "\n")
    code, data, _, _ = add(main, capsys)
    assert data["question"]["id"] == "Q1"


def test_ids_come_from_questions_even_when_predictions_are_lost(main, capsys):
    add(main, capsys)
    (main / "data" / "run-manifest" / "predictions.jsonl").write_text("")
    code, data, _, _ = add(main, capsys, question="After the loss?")
    assert code == 0 and data["question"]["id"] == "Q2"


# ------------------------------------------------------------------ code review r2 fixes

@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf"])
def test_a_non_finite_spend_is_refused(main, capsys, raw):
    code, data, _, _ = add(main, capsys, f"--usd={raw}", cls="spend")
    assert code == 1 and data["code"] == "bad_usd"


def test_a_ruling_resolved_with_a_relative_root_checks_clean_from_a_worktree(main, worktree, capsys,
                                                                            monkeypatch):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    monkeypatch.chdir(main)
    assert dw.main(["resolve", "Q1", "--why", "a test correction"]) == 0   # default --repo-root "."
    capsys.readouterr()
    assert [e for e in events(main) if e["type"] == "resolved"][-1]["file"] == "data/workstreams/alpha-work.md"
    monkeypatch.chdir(worktree)
    code, data, _, _ = run(Path("."), "check", capsys=capsys)
    assert code == 0 and data["problems"] == []


# ================================================================== S6 (overnight-112926): rulings
# turn into work and rules without a session remembering. Five behaviors, each red first:
#   1 show/pick: the first pick is recorded before the lean is shown
#   2 resolve writes a next item into the question's own workstream, whatever the route,
#     falling back to the organizer's file when that file refuses (org 9f condition)
#   3 a correction needs a one-line why and files a rule-candidate event
#   4 a ruling that rejects every option (option: none) is recordable
#   5 (tests/scripts/test_learning_ledger.py) the ledger reads rulings as a lane

WS_HEADER = """# Workstream: {name}

| Field | Value |
|---|---|
| **Status** | ACTIVE |
| **Owner** | aa |
| **Value** | V2 |
| **Size** | S |
| **Blocker** | none |
| **Files** | `new:tools/x.py` |

```json next
[
  {{
    "date": "2026-11-20",
    "action": "An existing next item already in the block",
    "done_when": "a dated section says it is done"
  }}
]
```
"""


def with_header(root, name):
    p = root / "data" / "workstreams" / f"{name}.md"
    p.write_text(WS_HEADER.format(name=name), encoding="utf-8")
    return p


def next_items(path):
    import workstream_state as wss
    text = path.read_text(encoding="utf-8")
    from datetime import date
    items, reasons = wss._read_next(wss._visible_lines(text), wss.read_header(text)["end"],
                                    date.today())
    assert reasons == []
    return items


# ---------------------------------------------------------------- 1 show / pick

def test_show_prints_the_question_without_the_lean(main, capsys):
    add(main, capsys)
    code, data, out, _ = run(main, "show", "Q1", capsys=capsys)
    assert code == 0 and data["question"]["id"] == "Q1"
    assert "the default" not in out                          # the lean's why
    for k in ("lean", "lean_label", "rests_on"):
        assert k not in data["question"]
    assert data["question"]["options"] == ["a: ship it now", "b: wait for part two"]
    assert SENTINEL not in out


def test_pick_records_the_first_pick_then_reveals_the_lean(main, capsys):
    add(main, capsys)
    code, data, _, _ = run(main, "pick", "Q1", "b", "--window", "aa", capsys=capsys)
    assert code == 0 and data["pick"] == "b" and data["lean"] == "a: the default"
    assert data["matches_lean"] is False
    ev = events(main)[-1]
    assert ev["type"] == "picked" and ev["id"] == "Q1" and ev["option"] == "b"
    assert ev["record_hash"] == dw.record_hash(ev)
    assert SENTINEL not in json.dumps(data)                   # the prediction stays hidden


def test_a_second_pick_is_refused(main, capsys):
    add(main, capsys)
    run(main, "pick", "Q1", "a", "--window", "aa", capsys=capsys)
    code, data, _, _ = run(main, "pick", "Q1", "b", "--window", "aa", capsys=capsys)
    assert code == 1 and data["code"] == "already_picked"
    assert [e["type"] for e in events(main)] == ["asked", "picked"]


@pytest.mark.parametrize("label,code_", [("c", "bad_pick"), ("", "bad_pick")])
def test_a_pick_must_be_an_option_or_none(main, capsys, label, code_):
    add(main, capsys)
    code, data, _, _ = run(main, "pick", "Q1", label, "--window", "aa", capsys=capsys)
    assert code == 1 and data["code"] == code_


def test_pick_none_is_allowed(main, capsys):
    add(main, capsys)
    code, data, _, _ = run(main, "pick", "Q1", "none", "--window", "aa", capsys=capsys)
    assert code == 0 and data["pick"] == "none"


def test_pick_on_a_resolved_or_unknown_question_is_refused(main, capsys):
    code, data, _, _ = run(main, "pick", "Q9", "a", "--window", "aa", capsys=capsys)
    assert code == 1 and data["code"] == "unknown_question"
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    code, data, _, _ = run(main, "pick", "Q1", "a", "--window", "aa", capsys=capsys)
    assert code == 1 and data["code"] == "already_resolved"


def test_resolve_carries_the_first_pick_and_its_outcome(main, capsys):
    add(main, capsys)                                         # predicts a
    run(main, "pick", "Q1", "b", "--window", "aa", capsys=capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["first_pick"] == "b" and "picked_before_lean" not in ev   # derived, never stored
    assert ev["first_pick_outcome"] == "correction"           # b against the hidden prediction a
    assert data["first_pick"] == "b"


def test_resolve_without_a_pick_records_none(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["first_pick"] is None and ev["first_pick_outcome"] is None


def test_a_picked_event_edited_by_hand_refuses_resolve(main, capsys):
    add(main, capsys)
    run(main, "pick", "Q1", "b", "--window", "aa", capsys=capsys)
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    qf.write_text(qf.read_text(encoding="utf-8").replace('"option": "b"', '"option": "a"'),
                  encoding="utf-8")
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] == "pick_record_edited"


# ---------------------------------------------------------------- 2 next item on resolve

def test_resolve_writes_a_next_item_into_the_owner_workstream(main, capsys):
    ws = with_header(main, "alpha-work")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    items = next_items(ws)
    assert len(items) == 2
    new = items[-1]
    assert "Q1" in new["action"] and "the owner cuts the branch" in new["action"]
    assert "a: ship it now" in new["action"]
    assert "Q1" in new["done_when"]
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["next_item"]["file"] == "data/workstreams/alpha-work.md"
    assert ev["next_item"]["status"] == "written"
    assert data["next_item"]["status"] == "written"


def test_an_unrouted_question_still_gets_its_next_item(main, capsys):
    """Org 9f, 12:3x: 22 of 46 resolutions were UNROUTED; routing must not gate the work."""
    ws = with_header(main, "delta-work")
    ws.write_text(ws.read_text(encoding="utf-8").replace("| **Owner** | aa |", "| **Owner** | unheld |"),
                  encoding="utf-8")                           # held by no session: UNROUTED
    add(main, capsys, owner="delta-work")
    rule(main, "delta-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["route_at_resolve"].startswith("UNROUTED")
    assert len(next_items(ws)) == 2 and ev["next_item"]["status"] == "written"


def test_a_refused_owner_file_falls_back_to_the_org_file_naming_both(main, capsys):
    """Org 9f condition: a file with no next block (as every backlog-exempt file has) refuses
    add_next; the ruling's work must not vanish."""
    org = with_header(main, "overnight-swarm")
    add(main, capsys)                                         # alpha-work: no header, no block
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    new = next_items(org)[-1]
    assert "data/workstreams/alpha-work.md" in new["action"]
    assert "no_header_table" in new["action"] and "Q1" in new["action"]
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["next_item"]["status"] == "fallback"
    assert ev["next_item"]["file"] == "data/workstreams/overnight-swarm.md"
    assert ev["next_item"]["intended"] == "data/workstreams/alpha-work.md"
    assert ev["next_item"]["refusal"] == "no_header_table"
    assert data["next_item"]["status"] == "fallback"


def test_when_the_org_file_also_refuses_a_dated_section_carries_it(main, capsys):
    org = main / "data" / "workstreams" / "overnight-swarm.md"     # no header either
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    text = org.read_text(encoding="utf-8")
    assert "Q1" in text and "data/workstreams/alpha-work.md" in text and "no_header_table" in text
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["next_item"]["status"] == "fallback-section"


def test_when_every_write_refuses_the_resolve_still_lands_and_check_lists_it(main, capsys):
    ws = main / "data" / "workstreams"
    (ws / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-01-01", "exempt": ["overnight-swarm"]}), encoding="utf-8")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, out, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    assert data["next_item"]["status"] == "unwritten"
    assert "Q1" in data["next_item"]["action"]                # printed for a session to carry
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["next_item"]["status"] == "unwritten"
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 0 and data["problems"] == []
    assert [u["id"] for u in data["unwritten_next"]] == ["Q1"]


def test_resolve_before_this_change_has_no_next_item_and_check_stays_clean(main, capsys):
    """The live queue's 46 resolved events predate next_item; check must not call them problems."""
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    evs = events(main)
    old = {k: v for k, v in evs[-1].items() if k not in ("next_item", "record_hash")}
    evs[-1] = dw.sealed(old)
    qf.write_text("".join(json.dumps(e) + "\n" for e in evs), encoding="utf-8")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 0 and data["unwritten_next"] == []


# ---------------------------------------------------------------- 3 a correction needs a why

def test_a_correction_without_why_is_refused_and_nothing_is_written(main, capsys):
    add(main, capsys)                                         # predicts a
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: part two is close | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", capsys=capsys)
    assert code == 1 and data["code"] == "why_required"
    assert [e["type"] for e in events(main)] == ["asked"]


@pytest.mark.parametrize("why", ["", "   ", "two\nlines"])
def test_a_why_must_be_one_nonblank_line(main, capsys, why):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", why, capsys=capsys)
    assert code == 1 and data["code"] in ("why_required", "bad_why")


def test_a_correction_files_a_rule_candidate(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: part two is close | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "the lean ignored part two's date",
                           capsys=capsys)
    assert code == 0 and data["outcome"] == "correction"
    # Grok r1 F3 / Fable r1 F6: no second event to fail between appends; the candidate IS the
    # resolved event's why.
    assert [e["type"] for e in events(main)] == ["asked", "resolved"]
    res = events(main)[-1]
    assert res["why"] == "the lean ignored part two's date" and res["predicted"] == "a"
    c = dw.rule_candidates(events(main))
    assert len(c) == 1
    c = c[0]
    assert c["id"] == "Q1" and c["why"] == "the lean ignored part two's date"
    assert c["option"] == "b" and c["predicted"] == "a" and c["owner"] == "alpha-work"
    assert c["class"] == "scope" and c["closed"] is False
    assert data["rule_candidate"]["why"] == "the lean ignored part two's date"


def test_why_on_an_agreement_is_refused(main, capsys):
    """A why with no correction would file nothing; a silent no-op flag is refused."""
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", "--why", "x y z",
                           capsys=capsys)
    assert code == 1 and data["code"] == "why_on_agreement"


# ---------------------------------------------------------------- 4 a ruling that rejects every option

def test_option_none_resolves_as_new_direction(main, capsys):
    ws = with_header(main, "alpha-work")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: none | reason: back to the drawing board | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--why", "both options inherit the source fault",
                           capsys=capsys)
    assert code == 0 and data["outcome"] == "new-direction"
    res = [e for e in events(main) if e["type"] == "resolved"][0]
    assert res["option"] == "none" and res["outcome"] == "new-direction"
    assert len(dw.rule_candidates(events(main))) == 1
    new = next_items(ws)[-1]
    assert "Q1" in new["action"] and "none of the options" in new["action"]
    assert "back to the drawing board" in new["action"]


def test_option_none_needs_a_why_too(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: none | reason: no | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", capsys=capsys)
    assert code == 1 and data["code"] == "why_required"


@pytest.mark.parametrize("label", ["none", "None", "NONE"])
def test_add_refuses_an_option_labelled_none(main, capsys, label):
    code, data, _, _ = run(main, "add", "--owner", "alpha-work", "--class", "scope",
                           "--question", "q?", "--option", f"{label}: nothing",
                           "--option", "b: y", "--acts", "z", "--predict", "b",
                           "--predict-reason", "r", "--lean", "b: why",
                           *LEAN[2:], capsys=capsys)
    assert code == 1 and data["code"] == "reserved_option"


def test_check_accepts_a_new_direction_ruling(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: none | reason: redo | window: aa")
    run(main, "resolve", "Q1", "--why", "both shapes miss the fault", capsys=capsys)
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert code == 0 and data["problems"] == []


# ---------------------------------------------------------------- rule-candidate closure

def _legacy_close(main, qid, to):
    """A candidate-closed event as close-candidate wrote it before a close kind was required
    (Grok 2576.F2): the shape every close in the live queue from before S1 has."""
    dw.append(dw.paths(main)["questions"],
              dw.sealed({"type": "candidate-closed", "id": qid, "at": dw.now(), "to": to}))


def test_close_candidate_records_where_the_rule_went(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    code, data, _, _ = run(main, "close-candidate", "Q1", "--to", "feedback_real_rule.md",
                           "--close-kind", "memory", capsys=capsys)
    assert code == 0
    closed = [e for e in events(main) if e["type"] == "candidate-closed"]
    assert [(e["id"], e["to"]) for e in closed] == [("Q1", "feedback_real_rule.md")]
    code, data, _, _ = run(main, "close-candidate", "Q1", "--to", "framework/notes.md",
                           "--close-kind", "pointer", capsys=capsys)
    assert code == 1 and data["code"] == "candidate_already_closed"


def test_close_candidate_needs_an_open_candidate(main, capsys):
    code, data, _, _ = run(main, "close-candidate", "Q4", "--to", "memory/x.md",
                           "--close-kind", "pointer", capsys=capsys)
    assert code == 1 and data["code"] == "no_candidate"


def test_rule_candidates_lists_open_ones_only(main, capsys):
    add(main, capsys)
    add(main, capsys, question="Another question?")
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    rule(main, "alpha-work", "RULING Q2 | option: b | reason: y | window: aa")
    run(main, "resolve", "Q1", "--why", "first why here", capsys=capsys)
    run(main, "resolve", "Q2", "--why", "second why here", capsys=capsys)
    _legacy_close(main, "Q1", "memory/x.md")
    p = dw.paths(main)
    cands = dw.rule_candidates(dw.load_events(p["questions"]))
    assert [(c["id"], c["closed"]) for c in cands] == [("Q1", True), ("Q2", False)]


# ---------------------------------------------------------------- r1 fixes (Grok + Fable, 2026-11-28)

def test_an_org_question_whose_org_file_refuses_add_next_gets_a_dated_section(main, capsys):
    """Grok r1 F2 / Fable r1 F3: the owner file IS the org file, and add_section must still run."""
    org = main / "data" / "workstreams" / "overnight-swarm.md"   # heading only: no next block
    add(main, capsys, owner="org", cls="order")
    rule(main, "overnight-swarm", "RULING Q1 | option: a | reason: fine | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0 and data["next_item"]["status"] == "fallback-section"
    assert "Q1 ruling: next item" in org.read_text(encoding="utf-8")


def test_a_why_on_a_resolved_event_is_an_open_candidate_until_closed(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a one line why", capsys=capsys)
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert data["rule_candidates_open"] == ["Q1"]
    _legacy_close(main, "Q1", "memory/feedback_x.md")
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert data["rule_candidates_open"] == []


def test_check_says_first_picks_feed_the_rung(main, capsys):
    """Was test_check_says_first_picks_are_display_only; Q54 (2026-11-28) made picks feed the rung."""
    code, data, _, _ = run(main, "check", capsys=capsys)
    assert "Q54" in data["first_picks"] and "blind" in data["first_picks"]
    assert "display-only" not in data["first_picks"]


# ---------------------------------------------------------------- follow-on (org 1e, Fable r2)
# 3.F1: unwritten_next existed only in `check` output, and nothing ran `check` (grep over
# tools/launchd, .claude/skills, standup_collect.py, framework/templates, morning_page.py: 0).
# A ruling whose next item went unwritten produced no visible work. /standup now reads it.

REPO = Path(__file__).resolve().parents[2]


def test_standup_collect_runs_decision_check_read_only(tmp_path):
    import standup_collect as sc
    for ro in (False, True):
        argv = sc.commands("2026-01-02", read_only=ro, root=tmp_path)["decision_check"]
        assert argv == ["tools/decision_write.py", "--repo-root", ".", "check"]


def test_the_standup_skill_renders_unwritten_next_in_step_1_and_the_template():
    skill = (REPO / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    anchor = "Learning lanes: [due_total] due across [N] lanes"
    step1, template = skill[:skill.index(anchor)], skill[skill.index(anchor):]
    assert "results.decision_check.data" in step1 and "unwritten_next" in step1
    block = "\n".join(template.splitlines()[:5])
    assert "unwritten_next" in block and "rule_candidates_open" in block


def test_check_on_a_live_shaped_queue_lists_the_unwritten_item_for_standup(main, capsys):
    """The exact JSON standup reads: id, intended file, refusals and the action to carry."""
    ws = main / "data" / "workstreams"
    (ws / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-01-01", "exempt": ["overnight-swarm"]}), encoding="utf-8")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    code, data, _, _ = run(main, "check", capsys=capsys)
    u = data["unwritten_next"][0]
    assert u["id"] == "Q1" and u["intended"] == "data/workstreams/alpha-work.md"
    assert u["refusals"] and "Q1" in u["action"]


# 3.F6: new_directions was counted after the lean_shown skip, so every shown-lean option-none
# ruling (all live rulings carry a shown lean) read 0.

def test_a_shown_lean_new_direction_is_counted_but_never_moves_the_rung():
    evs = [{"type": "asked", "id": "Q1", "class": "scope", "lean_shown": True},
           {"type": "resolved", "id": "Q1", "outcome": "new-direction", "lean_shown": True,
            "at": "2026-01-01T00:00:00+00:00"}]
    c = dw.ladder(evs)["scope"]
    assert c["new_directions"] == 1 and c["corrections"] == 0 and c["shown_rulings"] == 1


# 3.F7: a transient lock on the owner file misfiled the item into the org file for good.

@pytest.mark.parametrize("code_", ["lock_timeout", "concurrent_modification"])
def test_a_transient_add_next_failure_is_retried_once_before_falling_back(main, capsys,
                                                                          monkeypatch, code_):
    import workstream_write as ww
    ws = with_header(main, "alpha-work")
    real, calls = ww.add_next, []

    def flaky(path, action, done_when):
        calls.append(path)
        if len(calls) == 1:
            raise ww.WriteError(code_, "busy")
        return real(path, action, done_when)

    monkeypatch.setattr(ww, "add_next", flaky)
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0 and data["next_item"]["status"] == "written"
    assert len(next_items(ws)) == 2 and [Path(c).name for c in calls] == ["alpha-work.md"] * 2


def test_a_real_refusal_is_not_retried(main, capsys, monkeypatch):
    import workstream_write as ww
    real, calls = ww.add_next, []

    def counting(path, action, done_when):
        calls.append(Path(path).name)
        return real(path, action, done_when)

    monkeypatch.setattr(ww, "add_next", counting)
    with_header(main, "overnight-swarm")
    add(main, capsys)                                   # alpha-work has no header: a refusal
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert calls == ["alpha-work.md", "overnight-swarm.md"]


# 3.F8: the ledger docstring named five lanes above a six-lane table.

def test_the_ledger_docstring_counts_six_lanes():
    import learning_ledger as ll
    doc = ll.__doc__
    assert "reads all five" not in doc and "five places" not in doc


# ---------------------------------------------------------------- r3 (Fable F1 P0 = Grok F1)
# The rendering instruction printed "check failed" and dropped unwritten_next whenever check's
# status was "problems", which any of ten unrelated problem sources sets, while the list sat in
# the same JSON. Only a source with no data is "unavailable"; the list prints whatever status.

def _decision_paragraph():
    skill = (REPO / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    start = skill.index("**Decision queue (from `results.decision_check.data`")
    return skill[start:skill.index("\n\n", start)]


def test_the_standup_paragraph_prints_unwritten_next_whatever_the_status():
    p = _decision_paragraph()
    assert "whatever `status` says" in p
    assert "when `results.decision_check.data` is null" in p    # null data: unavailable
    assert "or `status` is `problems`" not in p


def test_the_standup_paragraph_does_not_promise_a_top_3_slot():
    """Fable r3 F3: the Top 3 algorithm admits no decision-queue entry."""
    assert "Top 3" not in _decision_paragraph()


def test_a_retry_that_succeeds_seals_no_refusal(main, capsys, monkeypatch):
    """Fable r3 F2: a cleared lock_timeout was sealed as next_item.refusal beside 'written'."""
    import workstream_write as ww
    with_header(main, "alpha-work")
    real, calls = ww.add_next, []

    def flaky(path, action, done_when):
        calls.append(1)
        if len(calls) == 1:
            raise ww.WriteError("lock_timeout", "busy")
        return real(path, action, done_when)

    monkeypatch.setattr(ww, "add_next", flaky)
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    ev = [e for e in events(main) if e["type"] == "resolved"][0]
    assert ev["next_item"]["status"] == "written" and ev["next_item"]["refusal"] is None


def test_the_standup_paragraph_shows_a_check_refusal_as_unavailable():
    """Fable r4 F1 (org 1e: a silent pass): check's own refusal emits {"status": "error"} with no
    lists, which the collector marks partial; it must print as unavailable, never as nothing."""
    p = _decision_paragraph()
    assert "any other `status`" in p and "Decision queue unavailable" in p
    assert "only when `results.decision_check.data` is null" not in p


def test_a_check_refusal_is_the_error_shape_the_paragraph_names(main, capsys):
    (main / "data" / "workstreams" / "orchestration.md").write_text("# org\n", encoding="utf-8")
    code, data, _, _ = run(main, "check", capsys=capsys)      # both org files: org_file_split
    assert code == 1 and data["status"] == "error" and "unwritten_next" not in data


# ---------------------------------------------------------------- mutation survivors (S6, b60dbf45)
# output/analysis/112826-s6-mutation-decision_write-b60dbf45.json: 8 survivors, each a test gap.

@pytest.mark.parametrize("window", ["", "   "])
def test_pick_refuses_a_blank_window(main, capsys, window):           # survivor line 767
    add(main, capsys)
    code, data, _, _ = run(main, "pick", "Q1", "a", "--window", window, capsys=capsys)
    assert code == 1 and data["code"] == "blank_field"
    assert [e["type"] for e in events(main)] == ["asked"]


@pytest.mark.parametrize("to", ["", "   "])
def test_close_candidate_refuses_a_blank_target(main, capsys, to):    # survivor line 859
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a one line why", capsys=capsys)
    code, data, _, _ = run(main, "close-candidate", "Q1", "--to", to, capsys=capsys)
    assert code == 1 and data["code"] == "blank_field"
    assert dw.rule_candidates(events(main))[0]["closed"] is False


def test_close_candidate_prints_where_the_rule_went(main, capsys):    # survivor line 869
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a one line why", capsys=capsys)
    to = "a one-off ruling with nothing to generalize"
    code, data, _, _ = run(main, "close-candidate", "Q1", "--to", to, "--close-kind", "no-rule",
                           capsys=capsys)
    assert data == {"status": "ok", "id": "Q1", "to": to, "close_kind": "no-rule"}


def test_both_org_files_leave_the_item_unwritten_naming_the_split(main, capsys):   # 825
    (main / "data" / "workstreams" / "orchestration.md").write_text("# org\n", encoding="utf-8")
    add(main, capsys)                                   # alpha-work: no header, add_next refuses
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    n = data["next_item"]
    assert n["status"] == "unwritten" and n["refusals"] == ["no_header_table", "org_file_split"]


def test_an_org_question_tries_add_next_on_the_org_file_once(main, capsys, monkeypatch):  # 828
    import workstream_write as ww
    real, calls = ww.add_next, []

    def counting(path, action, done_when):
        calls.append(Path(path).name)
        return real(path, action, done_when)

    monkeypatch.setattr(ww, "add_next", counting)
    add(main, capsys, owner="org", cls="order")         # org file has no header: refuses
    rule(main, "overnight-swarm", "RULING Q1 | option: a | reason: fine | window: org")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert calls == ["overnight-swarm.md"]
    assert data["next_item"]["status"] == "fallback-section"


def test_an_unwritten_item_records_every_refusal_in_order(main, capsys):  # 833, 841
    ws = main / "data" / "workstreams"
    with_header(main, "overnight-swarm")
    org = ws / "overnight-swarm.md"
    org.write_text(org.read_text(encoding="utf-8").replace("```json next", "```json"),
                   encoding="utf-8")                    # org: no next block, add_next refuses
    (ws / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-01-01", "exempt": ["overnight-swarm"]}), encoding="utf-8")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    n = data["next_item"]
    assert n["status"] == "unwritten"
    assert n["refusals"] == ["no_header_table", "next_block_invalid", "exempt_workstream"]


def test_an_agreement_carries_no_rule_candidate(main, capsys):          # survivor line 940
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0 and "rule_candidate" not in data


# ================================================================== Q53 and Q54 (Nick, ruled
# 2026-11-28 21:29). Q53 "owner": a question routes from its workstream header's own Owner row,
# never from the sessions board, which went stale on 11-27 and left 6 of 6 open questions
# UNROUTED. Q54 "yes": the two-step is the default. list, show, takeover and the listing the
# morning page renders withhold the lean of an open question until its first pick is recorded,
# and a recorded first pick feeds the trust ladder's rung as a blind item.

def set_owner(root, slug, *owners, table=True):
    """Give a workstream file a header table with one Owner row per value in `owners`."""
    p = root / "data" / "workstreams" / f"{slug}.md"
    rows = "".join(f"| **Owner** | {o} |\n" for o in owners)
    head = (f"| Field | Value |\n|---|---|\n| **Status** | ACTIVE |\n{rows}\n" if table else rows)
    p.write_text(f"# Workstream: {slug}\n\n{head}\nBody prose.\n", encoding="utf-8")
    return p


def test_Q53_a_question_routes_to_its_workstreams_owner_row(main, capsys):
    set_owner(main, "alpha-work", "s1")
    set_owner(main, "beta-work", "s2")
    add(main, capsys, owner="alpha-work", question="q1?")
    add(main, capsys, owner="beta-work", question="q2?")
    add(main, capsys, owner="org", cls="order", question="q3?")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert code == 0
    assert {q["id"]: q["route"] for q in data["open"]} == {"Q1": "s1", "Q2": "s2", "Q3": "org"}


def test_Q53_the_sessions_board_is_not_read_for_routing(main, capsys):
    """The fixture board gives alpha-work to aa; the Owner row says s9, and the Owner row wins.
    Deleting the board changes nothing."""
    set_owner(main, "alpha-work", "s9")
    add(main, capsys)
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"] == "s9"
    assert "board" not in data and data["routing"].startswith("ok")
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").unlink()
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"] == "s9"


@pytest.mark.parametrize("owners,table,expected", [
    ((), True, "UNROUTED: delta-work has no Owner row"),
    (("s1",), False, "UNROUTED: delta-work has no Owner row"),          # a row outside any table
    (("s1", "s2"), True, "UNROUTED: delta-work has more than one Owner row"),
    (("unheld",), True, "UNROUTED: delta-work Owner row is unheld"),
    (("s1 (S6)",), True, "UNROUTED: delta-work Owner row 's1 (S6)' is not a session name"),
])
def test_Q53_an_owner_row_that_names_no_one_session_is_unrouted_with_its_reason(
        main, capsys, owners, table, expected):
    set_owner(main, "delta-work", *owners, table=table)
    add(main, capsys, owner="delta-work")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"] == expected


def test_Q53_a_missing_workstream_file_is_unrouted(main, capsys):
    add(main, capsys, owner="delta-work")
    (main / "data" / "workstreams" / "delta-work.md").unlink()
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"] == "UNROUTED: no workstream file data/workstreams/delta-work.md"


def test_Q53_only_the_first_header_table_is_read(main, capsys):
    p = set_owner(main, "alpha-work", "s1")
    p.write_text(p.read_text(encoding="utf-8")
                 + "\n| Field | Value |\n|---|---|\n| **Owner** | s2 |\n", encoding="utf-8")
    add(main, capsys)
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert data["open"][0]["route"] == "s1"


def test_Q53_resolve_records_the_owner_row_route(main, capsys):
    set_owner(main, "alpha-work", "s1")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: s1")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 0
    assert [e for e in events(main) if e["type"] == "resolved"][0]["route_at_resolve"] == "s1"


def test_Q53_show_reports_the_owner_row_route(main, capsys):
    set_owner(main, "alpha-work", "s1")
    add(main, capsys)
    code, data, _, _ = run(main, "show", "Q1", capsys=capsys)
    assert data["route"] == "s1"


# ---------------------------------------------------------------- Q54: the lean is withheld

HIDDEN = ("lean", "lean_label", "rests_on")


def test_Q54_list_withholds_the_lean_until_the_first_pick(main, capsys):
    add(main, capsys)
    code, data, out, _ = run(main, "list", "--json", capsys=capsys)
    q = data["open"][0]
    assert all(k not in q for k in HIDDEN) and q["lean_withheld"] is True
    assert "the default" not in out
    run(main, "pick", "Q1", "b", "--window", "s1", capsys=capsys)
    code, data, out, _ = run(main, "list", "--json", capsys=capsys)
    q = data["open"][0]
    assert q["lean"] == "a: the default" and q["lean_withheld"] is False


def test_Q54_the_listing_the_morning_page_renders_withholds_the_lean(main, capsys):
    add(main, capsys)
    add(main, capsys, question="Second?")
    run(main, "pick", "Q2", "a", "--window", "s1", capsys=capsys)
    qs, _status = dw.listing(dw.paths(dw.resolve_main(main)))
    by = {q["id"]: q for q in qs}
    assert all(k not in by["Q1"] for k in HIDDEN)
    assert by["Q2"]["lean_label"] == "a"


def test_Q54_takeover_withholds_the_lean_of_unpicked_questions(main, capsys):
    add(main, capsys, owner="org", cls="order", question="Land which first?")
    code, data, out, _ = run(main, "takeover", "--org", "org", capsys=capsys)
    assert code == 0 and all(k not in data["org_questions"][0] for k in HIDDEN)
    assert "the default" not in out


def test_Q54_show_reveals_the_lean_after_the_pick(main, capsys):
    add(main, capsys)
    run(main, "pick", "Q1", "a", "--window", "s1", capsys=capsys)
    code, data, _, _ = run(main, "show", "Q1", capsys=capsys)
    assert data["question"]["lean"] == "a: the default"
    assert data["question"]["lean_withheld"] is False


def test_Q54_a_hand_edited_pick_keeps_the_lean_withheld(main, capsys):
    add(main, capsys)
    run(main, "pick", "Q1", "b", "--window", "s1", capsys=capsys)
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    qf.write_text(qf.read_text(encoding="utf-8").replace('"window": "s1"', '"window": "s2"'),
                  encoding="utf-8")
    code, data, _, _ = run(main, "list", "--json", capsys=capsys)
    assert all(k not in data["open"][0] for k in HIDDEN)


# ---------------------------------------------------------------- Q54: first picks feed the rung

def _picked_history(outcomes, shown=True, cls="scope"):
    """asked + picked + resolved per item. Every resolve shows the lean (lean_shown True) and agrees;
    the first pick's outcome is what the ladder must score."""
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    evs = []
    for i, fo in enumerate(outcomes, 1):
        at = lambda h: (t0 + timedelta(days=i, hours=h)).isoformat()   # noqa: E731
        evs += [{"type": "asked", "id": f"Q{i}", "class": cls, "lean_shown": shown, "at": at(0)},
                dw.sealed({"type": "picked", "id": f"Q{i}", "at": at(1), "option": "a", "window": "s",
                           "unseen": True}),
                {"type": "resolved", "id": f"Q{i}", "outcome": "agree", "lean_shown": shown,
                 "at": at(2), "first_pick": "a" if fo == "agree" else "b",
                 "first_pick_outcome": fo}]
    return evs, t0


def test_Q54_twenty_agreeing_first_picks_climb_even_when_the_lean_was_shown_after():
    evs, t0 = _picked_history(["agree"] * 20)
    from datetime import timedelta
    c = dw.ladder(evs, now=t0 + timedelta(days=22))["scope"]
    assert c["rung"] == "R2" and c["blind_rulings"] == 20 and c["shown_rulings"] == 0
    assert c["first_picks"] == 20 and c["first_picks_fed"] == 20


def test_Q54_a_first_pick_correction_resets_to_R1_though_the_ruling_agreed():
    evs, t0 = _picked_history(["agree"] * 20 + ["correction"])
    from datetime import timedelta
    c = dw.ladder(evs, now=t0 + timedelta(days=23))["scope"]
    assert c["rung"] == "R1" and c["corrections"] == 1 and c["agreements_since_correction"] == 0
    assert c["first_pick_corrections"] == 1


def test_Q54_a_capture_that_showed_the_lean_before_the_pick_is_not_blind():
    import ask_capture as ac
    evs, t0 = _picked_history(["agree"])
    p = {"tool_name": "AskUserQuestion", "session_id": "s", "tool_use_id": None,
         "tool_input": {"questions": [{"question": "Q1: which?", "header": "H",
                                       "options": [{"label": "a (Recommended)"}, {"label": "b"}]}]},
         "tool_response": {"answers": {"Q1: which?": "a (Recommended)"}}}
    from datetime import timedelta
    before = ac.rows_from(p, source="backfill", at=(t0 + timedelta(days=1, minutes=30)).isoformat())
    after = ac.rows_from(p, source="backfill", at=(t0 + timedelta(days=1, minutes=90)).isoformat())
    c = dw.ladder(evs, now=t0 + timedelta(days=3), captures=before)["scope"]
    assert c["blind_rulings"] == 0 and c["shown_rulings"] == 1 and c["first_picks_fed"] == 0
    c = dw.ladder(evs, now=t0 + timedelta(days=3), captures=after)["scope"]
    assert c["blind_rulings"] == 1 and c["first_picks_fed"] == 1


def test_Q54_pick_then_resolve_counts_one_blind_ruling_end_to_end(main, capsys):
    add(main, capsys)                                          # predicts a, lean shown True
    run(main, "pick", "Q1", "a", "--window", "s1", "--unseen", capsys=capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: s1")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    code, data, _, _ = run(main, "check", capsys=capsys)
    c = data["ladder"]["scope"]
    assert c["blind_rulings"] == 1 and c["shown_rulings"] == 0 and c["first_picks_fed"] == 1


def test_r2F1_a_pick_without_unseen_is_counted_and_never_feeds_the_rung(main, capsys):
    """Fable r2 F1 (P0): a paraphrased chat-box ask before `add` cannot be tied by text, so a
    pick is blind only on the recording session's attestation (--unseen). Fail closed."""
    add(main, capsys)
    run(main, "pick", "Q1", "a", "--window", "s1", capsys=capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: fine | window: s1")
    run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    code, data, _, _ = run(main, "check", capsys=capsys)
    c = data["ladder"]["scope"]
    assert c["first_picks"] == 1 and c["first_picks_fed"] == 0 and c["blind_rulings"] == 0


def test_r2F1_the_picked_event_records_the_attestation(main, capsys):
    add(main, capsys)
    run(main, "pick", "Q1", "a", "--window", "s1", "--unseen", capsys=capsys)
    picks = [e for e in dw.load_events(dw.paths(main)["questions"]) if e.get("type") == "picked"]
    assert picks[0]["unseen"] is True and dw.record_hash(picks[0]) == picks[0]["record_hash"]


def test_r2F1_a_first_pick_with_no_picked_event_is_not_blind():
    """A resolved event's first_pick is copied from a picked event; without one (hand-made data)
    there is no attestation, so it never feeds the rung."""
    e = {"type": "resolved", "id": "Q1", "first_pick": "a", "first_pick_outcome": "agree"}
    assert dw.blind_pick(e, {}, {}, {}) is False


def test_Q54_check_says_first_picks_feed_the_rung():
    assert "display-only" not in dw.FIRST_PICKS_NOTE
    assert "Q54" in dw.FIRST_PICKS_NOTE and "blind" in dw.FIRST_PICKS_NOTE


@pytest.mark.parametrize("key", [None, 5])
def test_asks_problems_names_a_row_whose_key_is_null_or_a_number(tmp_path, key):
    """S16 staging INSTALL step 2a (gate-coverage review F1, owed before the ask_capture hook is
    installed): `[:12]` on a null or numeric key raised TypeError, so `check` printed no JSON
    and /standup showed the decision queue as unavailable."""
    led = tmp_path / "asks.jsonl"
    led.write_text(json.dumps({"type": "ask", "key": key, "record_hash": "x"}) + "\n",
                   encoding="utf-8")
    probs = dw.asks_problems({"asks": led})
    assert len(probs) == 1 and "edited outside the tool" in probs[0]


# ---- Fable r1 F1 (P0, 2026-11-29): a chat-box question asked BEFORE `add` carries no Q id, so the
# capture that showed its lean could not be tied to the question, and a later pick counted blind.

def _untied_capture(question, labels, answer, at):
    import ask_capture as ac
    p = {"tool_name": "AskUserQuestion", "session_id": "s", "tool_use_id": None,
         "tool_input": {"questions": [{"question": question, "header": "Route",
                                       "options": [{"label": l} for l in labels]}]},
         "tool_response": {"answers": {question: answer}}}
    return ac.rows_from(p, source="backfill", at=at)


def _one_filed(question="Which way should routing go?", options=("a: owner row", "b: the board")):
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    at = lambda h: (t0 + timedelta(hours=h)).isoformat()   # noqa: E731
    evs = [{"type": "asked", "id": "Q1", "class": "scope", "lean_shown": True, "at": at(1),
            "question": question, "options": list(options)},
           dw.sealed({"type": "picked", "id": "Q1", "at": at(2), "option": "a", "window": "s",
                      "unseen": True}),
           {"type": "resolved", "id": "Q1", "outcome": "agree", "lean_shown": True, "at": at(3),
            "first_pick": "a", "first_pick_outcome": "agree"}]
    return evs, t0, at


def test_F1_an_untied_capture_with_the_same_question_text_makes_the_pick_shown():
    from datetime import timedelta
    evs, t0, at = _one_filed()
    caps = _untied_capture("which way should routing go?", ["owner row (Recommended)", "the board"],
                           "owner row (Recommended)", at(0))
    c = dw.ladder(evs, now=t0 + timedelta(days=2), captures=caps)["scope"]
    assert c["first_picks_fed"] == 0 and c["blind_rulings"] == 0


def test_F1_an_untied_capture_with_the_same_options_makes_the_pick_shown():
    from datetime import timedelta
    evs, t0, at = _one_filed()
    caps = _untied_capture("Routing: pick one", ["a: owner row (Recommended)", "b: the board"],
                           "a: owner row (Recommended)", at(0))
    c = dw.ladder(evs, now=t0 + timedelta(days=2), captures=caps)["scope"]
    assert c["first_picks_fed"] == 0 and c["blind_rulings"] == 0


def test_F1_an_untied_capture_of_another_question_leaves_the_pick_blind():
    from datetime import timedelta
    evs, t0, at = _one_filed()
    caps = _untied_capture("Lunch?", ["soup (Recommended)", "salad"], "soup (Recommended)", at(0))
    c = dw.ladder(evs, now=t0 + timedelta(days=2), captures=caps)["scope"]
    assert c["first_picks_fed"] == 1 and c["blind_rulings"] == 1


def test_F1_an_untied_capture_after_the_pick_leaves_the_pick_blind():
    from datetime import timedelta
    evs, t0, at = _one_filed()
    caps = _untied_capture("which way should routing go?", ["owner row (Recommended)", "the board"],
                           "owner row (Recommended)", at(2.5))
    c = dw.ladder(evs, now=t0 + timedelta(days=2), captures=caps)["scope"]
    assert c["first_picks_fed"] == 1


# ---- S6 mutation survivors (11-29)
def test_an_owner_that_resolves_outside_workstreams_is_unrouted(tmp_path):
    """Kills decision_write.py:359 RETURN_NONE (the Refusal route came back None)."""
    p = dw.paths(tmp_path)
    p["workstreams"].mkdir(parents=True)
    route = dw.owner_row_route(p, "../../escape")
    assert route.startswith("UNROUTED: ") and "outside" in route


# ---------------------------------------------------------------- seal predicates (round-grant r2)
def _sealed_asked(qid="Q1"):
    q = {"type": "asked", "id": qid, "owner": "org", "class": "scope", "question": "q?",
         "options": ["a: x", "b: y"], "acts": "z", "usd": None}
    q["question_hash"] = dw.question_hash(q)
    return dw.sealed(q)


def test_open_question_refuses_an_asked_record_edited_outside_the_tool():
    """Kills open_question's `if not record_sealed(q)` forced false: question_hash still
    verifies (BOUND fields untouched), only the record seal is broken."""
    q = _sealed_asked()
    assert dw.open_question([q], "Q1") is q
    edited = dict(q, lean_shown=True)            # not a BOUND field, so question_hash holds
    assert dw.question_sealed(edited) and not dw.record_sealed(edited)
    with pytest.raises(dw.Refusal) as exc:
        dw.open_question([edited], "Q1")
    assert exc.value.code == "question_record_edited"


def test_resolved_ids_is_the_sealed_resolved_set_only():
    """Kills resolved_ids returning None and the negated `== "resolved"` comparison."""
    asked = _sealed_asked("Q1")
    res = dw.sealed({"type": "resolved", "id": "Q1", "option": "a"})
    res2 = dw.sealed({"type": "resolved", "id": "Q2", "option": "b"})
    forged = dict(dw.sealed({"type": "resolved", "id": "Q3", "option": "a"}), option="b")
    pick = dw.sealed({"type": "picked", "id": "Q4", "option": "a"})
    assert dw.resolved_ids([asked, res, res2, forged, pick]) == {"Q1", "Q2"}
    assert dw.resolved_ids([asked, pick]) == set()


# ---------------------------------------------------------------- close kinds (swarm-120626c S1, RULING Q122)

def _candidate(main, capsys, monkeypatch):
    """Q1 resolved as a correction with a why: one open rule candidate. The memory tier is a
    folder under main holding feedback_real_rule.md."""
    import memory_write
    mem = main / "mem"
    mem.mkdir()
    (mem / "feedback_real_rule.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    monkeypatch.setattr(memory_write, "default_memory_dir", lambda: mem)
    (main / "framework").mkdir()
    (main / "framework" / "notes.md").write_text("notes\n", encoding="utf-8")
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: x | window: aa")
    run(main, "resolve", "Q1", "--why", "a one line why", capsys=capsys)


@pytest.mark.parametrize("to,kind,code,want", [
    ("feedback_real_rule.md", "memory", 0, "memory"),
    ("framework/notes.md", "pointer", 0, "pointer"),
    ("a one-off ruling with nothing to generalize", "no-rule", 0, "no-rule"),
    ("feedback_unwritten.md", "memory", 1, "close_contract"),
    ("framework/gone.md", "pointer", 1, "close_contract"),
    ("n/a", "no-rule", 1, "close_contract"),
    ("framework/notes.md", "promoted", 1, "bad_close_kind"),
])
def test_close_candidate_with_a_kind_goes_through_the_contract(main, capsys, monkeypatch, to,
                                                               kind, code, want):
    _candidate(main, capsys, monkeypatch)
    rc, data, _, _ = run(main, "close-candidate", "Q1", "--to", to, "--close-kind", kind,
                         capsys=capsys)
    assert rc == code, data
    if code == 0:
        assert data["close_kind"] == want
        c = dw.rule_candidates(dw.load_events(dw.paths(main)["questions"]))[0]
        assert c["closed"] and c["close_kind"] == want
    else:
        assert data["code"] == want
        c = dw.rule_candidates(dw.load_events(dw.paths(main)["questions"]))[0]
        assert not c["closed"], "a refused close writes nothing"


def test_set_close_outcome_refuses_with_no_close(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    rc, data, _, _ = run(main, "set-close-outcome", "Q1", "--close-kind", "memory", capsys=capsys)
    assert rc == 1 and data["code"] == "no_close"


def test_set_close_outcome_writes_once_and_refuses_a_second(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    _legacy_close(main, "Q1", "feedback_real_rule.md")
    c = dw.rule_candidates(dw.load_events(dw.paths(main)["questions"]))[0]
    assert c["closed"] and c["close_kind"] is None          # unclassified until a kind is set
    rc, data, _, _ = run(main, "set-close-outcome", "Q1", "--close-kind", "memory", capsys=capsys)
    assert rc == 0 and data == {"status": "ok", "id": "Q1", "to": "feedback_real_rule.md",
                                "close_kind": "memory"}
    rc, data, _, _ = run(main, "set-close-outcome", "Q1", "--close-kind", "no-rule",
                         capsys=capsys)
    assert rc == 1 and data["code"] == "close_kind_already_set"
    assert run(main, "check", capsys=capsys)[0] == 0


def test_set_close_outcome_refuses_a_close_the_contract_refuses(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    _legacy_close(main, "Q1", "feedback_real_rule.md")
    rc, data, _, _ = run(main, "set-close-outcome", "Q1", "--close-kind", "skill", capsys=capsys)
    assert rc == 1 and data["code"] == "close_contract"


def test_a_hand_written_close_kind_is_not_counted(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    _legacy_close(main, "Q1", "feedback_real_rule.md")
    q = dw.paths(main)["questions"]
    with q.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "candidate-outcome", "id": "Q1", "at": "x",
                             "close_kind": "memory", "record_hash": "forged"}) + "\n")
    assert dw.rule_candidates(dw.load_events(q))[0]["close_kind"] is None


@pytest.mark.parametrize("pick,code,refusal", [
    (None, 1, "ambiguous_ruling"),
    ("second", 0, None),
    ("first", 0, None),
    ("heading", 1, "bad_ruling_line"),
])
def test_resolve_ruling_line_picks_one_of_two_ruling_lines(main, capsys, pick, code, refusal):
    add(main, capsys)
    p = rule(main, "alpha-work", "RULING Q1 | option: a | reason: first | window: aa")
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: second | window: aa")
    lines = p.read_text(encoding="utf-8").splitlines()
    at = {"first": lines.index("RULING Q1 | option: a | reason: first | window: aa") + 1,
          "second": lines.index("RULING Q1 | option: a | reason: second | window: aa") + 1,
          "heading": 1}
    argv = ["resolve", "Q1", "--same-reason"] + (["--ruling-line", str(at[pick])] if pick else [])
    rc, data, _, _ = run(main, *argv, capsys=capsys)
    assert rc == code, data
    if refusal:
        assert data["code"] == refusal
        if refusal == "ambiguous_ruling":
            assert "--ruling-line" in data["message"]
    else:
        assert run(main, "check", capsys=capsys)[0] == 0


# ------------------------------------------------------- S1 Do (7): each refusal prints the form
# swarm-120626c S1: the due friction rows on decision_write.py (output/swarm-120626c/
# s4-surfaces.txt) were refusals that burned a turn because the message named what was wrong
# and not what to type. One row per refusal: the message now carries the form to use.

def _add_args(**over):
    base = {"--owner": "alpha-work", "--class": "scope", "--question": "Ship part one first?",
            "--acts": "the owner cuts the branch", "--predict": "a",
            "--predict-reason": SENTINEL, "--rests-on": "data/workstreams/alpha-work.md:1",
            "--if-nothing": "the owner waits", "--group": "policy"}
    options = over.pop("options", ["a: ship it now", "b: wait for part two"])
    base.update(over)
    argv = ["add"]
    for k, v in base.items():
        argv += [k, v]
    for o in options:
        argv += ["--option", o]
    return argv


@pytest.mark.parametrize("over,code,needle", [
    ({"--owner": "nick"}, "unknown_owner", "alpha-work"),
    ({"--class": "policy"}, "unknown_class", "pass --class one of"),
    ({"options": ["skill-step: keep the tree key", "b: no"]}, "bad_option",
     "letters and digits only"),
    ({"options": ["Mac + Claude Code + Gmail", "b: no"]}, "bad_option",
     "letters and digits only"),
    ({"options": ["a: only one"], "--predict": "a"}, "too_few_options",
     "--option '<label>: <text>' at least twice"),
    ({"--rests-on": "finding 1633.F1 (output/x.md)"}, "bad_rests_on", "e.g. data/goals.md:12"),
    ({"--rests-on": "data/workstreams/alpha-work.md:9"}, "rests_on_missing",
     "the file ends at line 1"),
    ({"--rests-on": "data/no-such-file.md:3"}, "rests_on_missing", "no such file"),
])
def test_s1_add_refusal_prints_the_form_to_use(main, capsys, over, code, needle):
    rc, data, out, _ = run(main, *_add_args(**over), capsys=capsys)
    assert rc == 1 and data["code"] == code, out
    assert needle in data["message"], data["message"]


def test_s1_no_ruling_prints_the_ruling_line_to_write(main, capsys):
    add(main, capsys)
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] == "no_ruling"
    assert "RULING Q1 | option: <label> | reason: <why> | window: <session>" in data["message"]


def test_s1_reason_flag_on_a_correction_says_what_to_drop(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: b | reason: no | window: aa")
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", capsys=capsys)
    assert code == 1 and data["code"] == "reason_flag_on_correction"
    assert "drop --same-reason and --new-reason" in data["message"]


def test_s1_already_answered_names_the_topic_that_matched(main, capsys, monkeypatch):
    hit = {"topic": "pipeline-acme", "file": "data/x.md", "line": 3, "text": "a row"}
    monkeypatch.setattr(dw, "prior_rulings", lambda p, q: ([hit], []))
    code, data, _, _ = add(main, capsys, "--dry-run")
    assert code == 1 and data["code"] == "already_answered"
    assert "data/x.md:3 (topic pipeline-acme)" in data["message"]


def test_s1_a_refusal_prints_one_json_line(main, capsys):
    rc, data, out, _ = run(main, *_add_args(**{"--owner": "nick"}), capsys=capsys)
    assert rc == 1 and data["status"] == "error"
    assert out.strip().count("\n") == 0, out


@pytest.mark.parametrize("exc", [KeyError("boom"), ValueError("bad value"), OSError("disk")])
def test_s1_an_unexpected_exception_prints_one_json_line_and_exits_2(main, capsys, monkeypatch,
                                                                      exc):
    def boom(p, a):
        raise exc
    monkeypatch.setattr(dw, "cmd_add", boom)
    rc, data, out, _ = add(main, capsys)
    assert rc == 2 and data["status"] == "error" and data["code"] == "crash", out
    assert type(exc).__name__ in data["message"]
    assert out.strip().count("\n") == 0, out


def test_s1_set_close_outcome_on_a_question_with_no_candidate_is_refused_by_name(main, capsys):
    # mutation survivor at 0d26dc50 (cmd_set_close_outcome, `if not cands:`): without the
    # check the call crashed on cands[0], which the crash handler turns into code crash.
    code, data, out, _ = run(main, "set-close-outcome", "Q99", "--close-kind", "gate",
                             capsys=capsys)
    assert code == 1 and data["code"] == "no_candidate", out


# ---- Grok 2576.F2: every close-candidate goes through the contract, so a kind is required ----

def test_close_candidate_without_a_kind_is_refused_and_writes_nothing(main, capsys, monkeypatch):
    _candidate(main, capsys, monkeypatch)
    before = len(events(main))
    rc, data, _, _ = run(main, "close-candidate", "Q1", "--to", "feedback_real_rule.md",
                         capsys=capsys)
    assert rc == 1 and data["code"] == "missing_close_kind", data
    assert "--close-kind" in data.get("error", "") + data.get("message", "") + json.dumps(data)
    assert len(events(main)) == before
    assert dw.rule_candidates(dw.load_events(dw.paths(main)["questions"]))[0]["closed"] is False


# ------------------------------------------------------------------ add --help (friction log)
# `--owner <person>` failed 10 times with unknown_owner; --class and --predict each failed once
# because --help did not say what they take. These pin the help text that now says it.

def add_help(capsys, monkeypatch):
    # argparse wraps help at the terminal width (COLUMNS) and breaks on hyphens, so at most
    # widths a class like "live-data-write" renders as "live- data-write" with the help intact
    # (Fable 2801.F3: 8 of 10 widths failed). Render unwrapped so the text is width-independent.
    monkeypatch.setenv("COLUMNS", "100000")
    with pytest.raises(SystemExit):
        dw.main(["add", "--help"])
    return " ".join(capsys.readouterr().out.split())


def test_add_help_says_owner_is_a_workstream_slug_or_org_never_a_person(capsys, monkeypatch):
    text = add_help(capsys, monkeypatch)
    assert "workstream slug" in text and "'org'" in text and "never a person" in text
    assert "ls data/workstreams/" in text


def test_add_help_lists_every_codified_class_from_the_validator_constant(capsys, monkeypatch):
    text = add_help(capsys, monkeypatch)
    for cls in dw.CLASSES:
        assert cls in text
    # Built from the constant, not a copy: a class added to CLASSES shows up in --help.
    monkeypatch.setitem(dw.CLASSES, "zz-new-class", "design")
    assert "zz-new-class" in add_help(capsys, monkeypatch)


def test_add_help_says_predict_takes_the_label_before_the_colon(capsys, monkeypatch):
    assert "label before the colon" in add_help(capsys, monkeypatch)


# One row per terminal width the suite may run under, including unset: the help text the
# tests read must not depend on it.
@pytest.mark.parametrize("columns", [None, "40", "60", "71", "80", "90", "120", "200"])
def test_add_help_text_does_not_depend_on_the_callers_terminal_width(capsys, monkeypatch,
                                                                     columns):
    if columns is None:
        monkeypatch.delenv("COLUMNS", raising=False)
    else:
        monkeypatch.setenv("COLUMNS", columns)
    text = add_help(capsys, monkeypatch)
    for cls in dw.CLASSES:
        assert f" {cls}," in text or f" {cls} " in text or text.endswith(f" {cls}")
    assert "workstream slug" in text and "label before the colon" in text


def test_predict_given_full_option_text_names_the_label_to_use(main, capsys):
    code, data, _, _ = add(main, capsys, predict="a: ship it now")
    assert code == 1 and data["code"] == "bad_prediction"
    assert "--predict a" in data["message"]


def _queue_len(root):
    """Non-blank lines across every file under data/run-manifest/, 0 when none exists yet.
    Every file, not only questions.jsonl: add appends predictions.jsonl FIRST (cmd_add), so a
    refusal that wrote a prediction would be missed by a questions-only count (Codex 2800 r2 F2)."""
    d = root / "data" / "run-manifest"
    if not d.is_dir():
        return 0
    return sum(1 for f in sorted(d.rglob("*")) if f.is_file()
               for line in f.read_text(encoding="utf-8").splitlines() if line.strip())


# One row per file add can write: a row in any of them counts, so "writes nothing" sees each.
@pytest.mark.parametrize("name", ["questions.jsonl", "predictions.jsonl", "other.jsonl"])
def test_queue_len_counts_a_row_in_every_run_manifest_file(main, name):
    before = _queue_len(main)
    f = main / "data" / "run-manifest" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write('{"x": 1}\n')
    assert _queue_len(main) == before + 1


# One row per spelling of a --predict value that is not a bare label. A spelling whose label is
# one of the options gets the hint; one whose label is not gets the plain refusal, no hint.
@pytest.mark.parametrize("predict,hint", [
    ("a: ship it now", "--predict a"),          # the full option text
    ("b: wait for part two", "--predict b"),    # the other option
    ("a:ship it now", "--predict a"),           # no space after the colon
    ("  a: ship it now  ", "--predict a"),      # surrounding whitespace
    ("c: not an option", None),                 # label is not one of the options
    ("A: ship it now", None),                   # labels are case-sensitive
    ("ship it now", None),                      # option text without its label
])
def test_predict_hint_table(main, capsys, predict, hint):
    before = _queue_len(main)
    code, data, _, _ = add(main, capsys, predict=predict)
    assert code == 1 and data["code"] == "bad_prediction"
    assert data["message"].startswith("--predict must be one of ['a', 'b']")
    if hint:
        assert data["message"].endswith(f"; pass the label before the colon: {hint}")
    else:
        assert "label before the colon" not in data["message"]
    assert _queue_len(main) == before


# The help change must not change what add accepts: a person's name, in any spelling, is still
# refused with the same code and writes nothing.
@pytest.mark.parametrize("owner", ["jane", "Jane", "Jane Doe", "jane-doe", "JANE"])
def test_add_still_refuses_a_person_as_owner(main, capsys, owner):
    before = _queue_len(main)
    code, data, _, _ = add(main, capsys, owner=owner)
    assert code == 1 and data["code"] == "unknown_owner"
    assert _queue_len(main) == before


# --- swarm 122226 S8, root fix 3: takeover reads the newest swarm brief's Organizer line -------

def brief(root, folder, org, ends):
    d = root / "output" / folder
    d.mkdir(parents=True, exist_ok=True)
    end = f"Ends at: {ends}\n" if ends else ""
    (d / "brief.md").write_text(f"# Swarm\n\nOrganizer: **{org}**\n{end}\n## Rules\n\nx\n",
                                encoding="utf-8")


def test_takeover_accepts_the_org_on_the_brief_with_no_sessions_board(main, capsys):
    """orchestration.md:2263 item 3."""
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").unlink()
    brief(main, "swarm-010227", "job-search-org-2", "2099-01-02T16:00-08:00")
    code, data, _, _ = run(main, "takeover", "--org", "job-search-org-2", capsys=capsys)
    assert code == 0 and data["org"] == "job-search-org-2"
    assert events(main)[-1]["org"] == "job-search-org-2"


@pytest.mark.parametrize("org,code", [("job-search-new", 0), ("job-search-old", 1)])
def test_the_newest_brief_is_the_one_that_ends_last_not_the_last_folder_name(main, capsys, org,
                                                                            code):
    brief(main, "swarm-123126", "job-search-old", "2098-12-31T23:00-08:00")
    brief(main, "swarm-010127", "job-search-new", "2099-01-01T03:00-05:00")
    brief(main, "swarm-999999", "job-search-old", None)          # no end: not counted
    got, data, _, _ = run(main, "takeover", "--org", org, capsys=capsys)
    assert got == code, data
    if code:
        assert data["code"] == "brief_disagrees" and "job-search-new" in data["message"]
        assert "swarm-010127" in data["message"]


def test_takeover_with_no_dated_brief_is_refused_and_writes_nothing(main, capsys):
    for f in (main / "output").glob("swarm-*/brief.md"):
        f.unlink()
    brief(main, "swarm-010227", "job-search-org-2", None)
    code, data, _, _ = run(main, "takeover", "--org", "job-search-org-2", capsys=capsys)
    assert code == 1 and data["code"] == "no_brief"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


# --- swarm 122226 S8, root fix 4: resolve writes the RULING line itself ------------------------

def ws_text(root, owner="alpha-work"):
    return (root / "data" / "workstreams" / f"{owner}.md").read_text(encoding="utf-8")


def write_args(option="a", reason="it is ready", window="job-search-s1"):
    return ["--option", option, "--reason", reason, "--window", window]


def test_one_resolve_call_records_the_ruling(main, capsys):
    """orchestration.md:2263 item 4: no hand-written line, no add-next first."""
    with_header(main, "alpha-work")
    add(main, capsys)
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert code == 0, data
    line = "RULING Q1 | option: a | reason: it is ready | window: job-search-s1"
    assert ws_text(main).splitlines().count(line) == 1
    ev = events(main)[-1]
    assert ev["type"] == "resolved" and ev["line_hash"] == dw.sha(line)
    assert ws_text(main).splitlines()[ev["line"] - 1] == line
    assert ev["file"] == "data/workstreams/alpha-work.md" and ev["next_item"]["status"] == "written"
    assert run(main, "check", capsys=capsys)[0] == 0


def test_one_call_clears_a_stale_next_item(main, capsys):
    """add_section refuses while the file's newest next item is old; resolve adds its own first."""
    import workstream_write as ww
    f = with_header(main, "alpha-work")
    f.write_text(re.sub(r'"date": "\d{4}-\d\d-\d\d"', '"date": "2020-01-01"',
                        f.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(ww.WriteError) as e:
        ww.add_section(f, "x", "y")
    assert e.value.code == "stale_next"
    add(main, capsys)
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert code == 0, data


@pytest.mark.parametrize("args,code", [
    (["--option", "a", "--reason", "r"], "ruling_flags"),
    (["--window", "w"], "ruling_flags"),
    (write_args(option="z"), "bad_ruling"),
    (write_args(reason="  "), "bad_ruling"),
    (write_args(window=" "), "bad_ruling"),
    (write_args(reason="one\nRULING Q1 | option: b | reason: x | window: y"), "bad_ruling"),
    (write_args(reason="x | window: other"), "bad_ruling"),
    (write_args(window="w | window: v"), "bad_ruling"),
    ([*write_args(), "--topic", "t", "--pattern", "ship"], "ruling_flags"),
    ([*write_args(), "--ruling-line", "3"], "ruling_flags"),
    (write_args(option="b"), "reason_flag_on_correction"),
])
def test_a_refused_ruling_writes_nothing(main, capsys, args, code):
    add(main, capsys)
    before, n = ws_text(main), len(events(main))
    got, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *args, capsys=capsys)
    assert got == 1 and data["code"] == code, data
    assert ws_text(main) == before and len(events(main)) == n


def test_a_correction_and_a_none_ruling_are_written_too(main, capsys):
    for qid, option in (("Q1", "b"), ("Q2", "none")):
        add(main, capsys, question=f"Question {qid}?")
        code, data, _, _ = run(main, "resolve", qid, "--why", "because", *write_args(option=option),
                               capsys=capsys)
        assert code == 0 and data["ruling"]["option"] == option, data


def test_a_ruling_line_already_in_the_file_is_not_written_twice(main, capsys):
    add(main, capsys)
    rule(main, "alpha-work", "RULING Q1 | option: a | reason: by hand | window: w")
    before = ws_text(main)
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert code == 1 and data["code"] == "ruling_exists" and ws_text(main) == before
    assert run(main, "resolve", "Q1", "--same-reason", capsys=capsys)[0] == 0


def refuse_section(monkeypatch):
    import workstream_write as ww

    def refuse(*a, **k):
        raise ww.WriteError("lock_timeout", "held")
    monkeypatch.setattr(ww, "add_section", refuse)


def test_a_rerun_after_a_refused_section_writes_no_second_next_item(main, capsys, monkeypatch):
    with_header(main, "alpha-work")
    add(main, capsys)
    with monkeypatch.context() as m:
        refuse_section(m)
        for _ in range(2):
            code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(),
                                   capsys=capsys)
            assert code == 1 and data["code"] == "ruling_not_written", data
            assert "lock_timeout" in data["message"]
    assert "RULING Q1" not in ws_text(main) and events(main)[-1]["type"] != "resolved"
    assert ws_text(main).count('"action": "Q1 ruled') == 1
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert code == 0 and data["next_item"]["status"] == "written", data
    assert ws_text(main).count('"action": "Q1 ruled') == 1
    assert run(main, "check", capsys=capsys)[0] == 0


@pytest.mark.parametrize("change", [{"option": "none"}, {"reason": "another reason"}])
def test_a_rerun_with_another_ruling_gets_its_own_next_item(main, capsys, monkeypatch, change):
    with_header(main, "alpha-work")
    add(main, capsys)
    with monkeypatch.context() as m:
        refuse_section(m)
        run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    how = ["--why", "because"] if "option" in change else ["--same-reason"]
    code, data, _, _ = run(main, "resolve", "Q1", *how, *write_args(**change), capsys=capsys)
    assert code == 0, data
    assert ws_text(main).count('"action": "Q1 ruled') == 2


def test_another_questions_recorded_item_is_not_reused(main, capsys, monkeypatch):
    with_header(main, "alpha-work")
    add(main, capsys)
    add(main, capsys, question="A second question?")
    with monkeypatch.context() as m:
        refuse_section(m)
        run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert run(main, "resolve", "Q2", "--same-reason", *write_args(), capsys=capsys)[0] == 0
    assert ws_text(main).count('"action": "Q2 ruled') == 1


def test_a_rerun_writes_the_next_item_that_no_file_took_the_first_time(main, capsys, monkeypatch):
    """An unwritten item is not recorded as written, so the rerun still writes it."""
    import workstream_write as ww
    with_header(main, "alpha-work")
    add(main, capsys)

    def refuse(*a, **k):
        raise ww.WriteError("lock_timeout", "held")
    with monkeypatch.context() as m:
        m.setattr(ww, "add_next", refuse)
        m.setattr(ww, "add_section", refuse)
        code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
        assert code == 1 and data["code"] == "ruling_not_written", data
    code, data, _, _ = run(main, "resolve", "Q1", "--same-reason", *write_args(), capsys=capsys)
    assert code == 0 and data["next_item"]["status"] == "written", data
    assert ws_text(main).count('"action": "Q1 ruled') == 1


def test_the_newest_brief_is_chosen_by_the_instant_not_by_the_text_of_its_end(main, capsys):
    brief(main, "swarm-010199", "job-search-later", "2099-01-01T21:00-08:00")
    brief(main, "swarm-010299", "job-search-earlier", "2099-01-01T23:00-05:00")   # 1 hour before
    assert run(main, "takeover", "--org", "job-search-later", capsys=capsys)[0] == 0
    code, data, _, _ = run(main, "takeover", "--org", "job-search-earlier", capsys=capsys)
    assert code == 1 and data["code"] == "brief_disagrees"
