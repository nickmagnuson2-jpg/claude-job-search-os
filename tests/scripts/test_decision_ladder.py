"""Tests for the trust ladder inside decision_write.py (overnight 2026-11-24, section S2).

(a) A class on BLIND_CLASSES is asked with no lean: the asked event says lean_shown false and
    `list` shows no lean. Every other class still needs one.
(b) ladder(): one function computes, per class, the blind record and the rung, from the
    rulings only (output/codify-ui-102726/03-plan.md D1, D2, D6).
(d) takeover reads the org row from the newest board table, not only the Workstreams table.

Generic fixtures only (public repo).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import decision_write as dw  # noqa: E402

BOARD = """# Sessions board

| Session | Owns now | Worktree | Status | Waiting on Nick? | Workstreams |
|---|---|---|---|---|---|
| **org** (job-search-zz) | landing order | none | ok | No | - |
| **aa** | a branch | wt | ok | No | alpha-work |
"""
CONTEXT = ["--rests-on", "data/facts.md:1", "--if-nothing", "the owner waits", "--group", "policy"]
LEAN = ["--lean", "a: the data favors it", *CONTEXT]
BLIND = dw.BLIND_CLASSES and sorted(dw.BLIND_CLASSES)[0]


@pytest.fixture
def main(tmp_path):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "alpha-work.md").write_text("# Workstream: alpha-work\n", encoding="utf-8")
    (root / "data" / "facts.md").write_text("a fact\n", encoding="utf-8")
    board = root / "output" / "overnight-merge-back"
    board.mkdir(parents=True)
    (board / "SESSIONS.md").write_text(BOARD, encoding="utf-8")
    return root


def run(root, capsys, *argv):
    code = dw.main(["--repo-root", str(root), *argv])
    out, _ = capsys.readouterr()
    try:
        data = json.loads(out) if out.strip() else None
    except ValueError:
        data = None
    return code, data


def add(root, capsys, cls, question, extra, predict="a"):
    return run(root, capsys, "add", "--owner", "alpha-work", "--class", cls,
               "--question", question, "--option", "a: yes", "--option", "b: no",
               "--acts", "the owner acts", "--predict", predict, "--predict-reason", "r", *extra)


def rule_and_resolve(root, capsys, qid, option, flag="--same-reason"):
    f = root / "data" / "workstreams" / "alpha-work.md"
    f.write_text(f.read_text(encoding="utf-8")
                 + f"\nRULING {qid} | option: {option} | reason: because | window: aa\n",
                 encoding="utf-8")
    args = ["resolve", qid] + ([flag] if flag else ["--why", "a test correction"])
    return run(root, capsys, *args)


def events(root):
    p = root / "data" / "run-manifest" / "questions.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# --- (a) blind add ---------------------------------------------------------------------------

def test_workstream_status_is_the_blind_class():
    assert dw.BLIND_CLASSES == {"workstream-status"}
    assert dw.BLIND_CLASSES <= set(dw.CLASSES)


def test_a_blind_class_is_asked_with_no_lean_and_lists_with_none(main, capsys):
    code, data = add(main, capsys, BLIND, "Is alpha done?", CONTEXT)
    assert code == 0, data
    asked = events(main)[-1]
    assert asked["lean_shown"] is False and asked["lean"] is None and asked["lean_label"] is None
    assert asked["rests_on"] == ["data/facts.md:1"] and asked["group"] == "policy"
    code, listed = run(main, capsys, "list", "--json")
    q = listed["open"][0]
    # Q54: unpicked, so the lean fields are withheld (absent); the stamp still says blind.
    assert all(k not in q for k in ("lean", "lean_label", "rests_on"))
    assert q["lean_shown"] is False and q["lean_withheld"] is True


def test_a_blind_class_refuses_a_lean(main, capsys):
    code, data = add(main, capsys, BLIND, "Is alpha done?", LEAN)
    assert code == 1 and data["code"] == "lean_on_blind_class"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


@pytest.mark.parametrize("cls", sorted(set(dw.CLASSES) - dw.BLIND_CLASSES - {"spend"}))
def test_every_other_class_is_asked_blind_without_a_lean(main, capsys, cls):
    # Was lean_required until 2026-12-03; a question is now blind by default (swarm-120326 L3).
    code, data = add(main, capsys, cls, "Ship it?", CONTEXT)
    assert code == 0, data
    assert data["question"]["lean_shown"] is False


def test_a_blind_question_still_needs_its_context_fields(main, capsys):
    with pytest.raises(SystemExit):
        add(main, capsys, BLIND, "Is alpha done?", ["--if-nothing", "x", "--group", "policy"])


def test_blind_seam_add_list_resolve_keeps_lean_shown_false(main, capsys):
    add(main, capsys, BLIND, "Is alpha done?", CONTEXT)
    code, data = rule_and_resolve(main, capsys, "Q1", "a")
    assert code == 0 and data["outcome"] == "agree" and data["lean_shown"] is False
    assert data["prediction"]["option"] == "a"
    resolved = events(main)[-1]
    assert resolved["type"] == "resolved" and resolved["lean_shown"] is False


# --- (b) the ladder ---------------------------------------------------------------------------

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def asked(i, cls, shown=False):
    return {"type": "asked", "id": f"Q{i}", "class": cls, "lean_shown": shown}


def resolved(i, outcome, day, shown=False):
    return {"type": "resolved", "id": f"Q{i}", "outcome": outcome, "lean_shown": shown,
            "at": (T0 + timedelta(days=day)).isoformat()}


def history(outcomes, cls="workstream-status", shown=False, start=1):
    evs = []
    for n, out in enumerate(outcomes):
        i = start + n
        evs += [asked(i, cls, shown), resolved(i, out, n, shown)]
    return evs


def at(day):
    return T0 + timedelta(days=day)


def test_twenty_blind_agreements_climb_to_r2():
    lad = dw.ladder(history(["agree"] * 20), now=at(20))["workstream-status"]
    assert lad["rung"] == "R2" and lad["agreements_since_correction"] == 20
    assert lad["blind_rulings"] == 20 and lad["corrections"] == 0


def test_nineteen_stay_at_r1():
    lad = dw.ladder(history(["agree"] * 19), now=at(19))["workstream-status"]
    assert lad["rung"] == "R1" and lad["agreements_since_correction"] == 19


def test_amendments_count_toward_the_climb_d6():
    lad = dw.ladder(history(["agree"] * 10 + ["amendment"] * 10), now=at(20))["workstream-status"]
    assert lad["rung"] == "R2" and lad["amendments"] == 10


def test_only_amendment_outcomes_count_as_amendments():
    """Mutation 2026-11-24 (decision_write.py ladder, NEGATE_CMP): 10 agree + 10 amendment
    counted 10 either way, so an unequal mix pins which outcome is counted."""
    lad = dw.ladder(history(["agree"] * 3 + ["amendment"]), now=at(4))["workstream-status"]
    assert lad["amendments"] == 1 and lad["agreements_since_correction"] == 4


def test_one_correction_demotes_and_resets_the_count_d1():
    lad = dw.ladder(history(["agree"] * 20 + ["correction"]), now=at(21))["workstream-status"]
    assert lad["rung"] == "R1" and lad["agreements_since_correction"] == 0
    assert lad["corrections"] == 1


def test_a_correction_at_r1_does_not_go_below_r1():
    lad = dw.ladder(history(["correction", "agree"]), now=at(2))["workstream-status"]
    assert lad["rung"] == "R1" and lad["agreements_since_correction"] == 1


def test_restored_by_another_twenty_after_a_correction():
    lad = dw.ladder(history(["agree"] * 20 + ["correction"] + ["agree"] * 20),
                    now=at(41))["workstream-status"]
    assert lad["rung"] == "R2" and lad["agreements_since_correction"] == 20


def test_shown_lean_rulings_never_feed_the_rung():
    evs = history(["agree"] * 5) + history(["agree"] * 30, shown=True, start=100)
    lad = dw.ladder(evs, now=at(40))["workstream-status"]
    assert lad["blind_rulings"] == 5 and lad["shown_rulings"] == 30 and lad["rung"] == "R1"


def test_a_shown_correction_does_not_demote():
    evs = history(["agree"] * 20) + history(["correction"], shown=True, start=100)
    assert dw.ladder(evs, now=at(21))["workstream-status"]["rung"] == "R2"


def test_order_is_by_resolve_time_not_file_order():
    evs = history(["agree"] * 20)
    late_fix = [asked(99, "workstream-status"), resolved(99, "correction", -1)]
    lad = dw.ladder(late_fix + evs, now=at(20))["workstream-status"]
    assert lad["rung"] == "R2" and lad["agreements_since_correction"] == 20


def test_days_since_sample_and_lapse_are_reported_not_applied_below_r3():
    lad = dw.ladder(history(["agree"] * 20), now=at(19 + 31))["workstream-status"]
    assert lad["days_since_sample"] == 31 and lad["lapsed"] is True
    assert lad["rung"] == "R2"          # D1(5): a lapse bites only from R3


def test_one_later_ruling_does_not_refresh_the_sample_clock():
    """Codex r1 1331.F1: D1(4) needs a fresh audited SAMPLE (D2: 20 items), not one ruling."""
    evs = history(["agree"] * 20)                     # sample complete on day 19
    evs += [asked(50, "workstream-status"), resolved(50, "agree", 29)]
    lad = dw.ladder(evs, now=at(50))["workstream-status"]
    assert lad["days_since_sample"] == 31 and lad["lapsed"] is True
    assert lad["days_since_ruling"] == 21


def test_a_second_block_of_twenty_is_a_fresh_sample():
    lad = dw.ladder(history(["agree"] * 40), now=at(45))["workstream-status"]
    assert lad["days_since_sample"] == 6 and lad["lapsed"] is False


def test_no_completed_sample_has_no_sample_clock():
    lad = dw.ladder(history(["agree"] * 19), now=at(60))["workstream-status"]
    assert lad["last_sample_at"] is None and lad["days_since_sample"] is None
    assert lad["lapsed"] is False and lad["days_since_ruling"] == 42


def test_a_correction_voids_the_sample_clock_until_twenty_more():
    lad = dw.ladder(history(["agree"] * 20 + ["correction"] + ["agree"] * 5),
                    now=at(30))["workstream-status"]
    assert lad["last_sample_at"] is None and lad["rung"] == "R1"


def test_classes_are_separate_and_open_questions_are_ignored():
    evs = history(["agree"] * 3, cls="scope") + history(["correction"], cls="design-shape", start=50)
    evs.append(asked(200, "scope"))
    lad = dw.ladder(evs, now=at(5))
    assert lad["scope"]["blind_rulings"] == 3 and lad["design-shape"]["corrections"] == 1


def test_ladder_reports_the_d2_threshold():
    assert dw.CLIMB_AT == 20 and dw.LAPSE_DAYS == 30


def test_each_class_record_carries_its_climb_threshold():
    """The page prints "of N" from the record, never from a constant of its own (1339.F1)."""
    lad = dw.ladder(history(["agree"] * 3), now=at(3))["workstream-status"]
    assert lad["climb_at"] == dw.CLIMB_AT


def test_check_carries_the_ladder(main, capsys):
    add(main, capsys, BLIND, "Is alpha done?", CONTEXT)
    code, data = rule_and_resolve(main, capsys, "Q1", "b", flag=None)   # predicted a
    assert code == 0 and data["outcome"] == "correction"
    code, data = run(main, capsys, "check")
    assert code == 0
    assert data["ladder"]["workstream-status"]["corrections"] == 1
    assert data["ladder"]["workstream-status"]["rung"] == "R1"


# --- (d) takeover reads the newest table ------------------------------------------------------

NEW_TABLE = """# Sessions board

## Live sessions (newest)

| Session (name [ref]) | Owns now | Worktree / branch | Status | Log current? |
|---|---|---|---|---|
| **org** (job-search-new) [abc123] | org | none | ok | yes |
| ff [def456] | former org | none | closed | yes |

## Live sessions (older)

| Session | Owns now | Worktree | Status | Waiting on Nick? | Workstreams |
|---|---|---|---|---|---|
| **org** (job-search-old) | landing order | none | ok | No | - |
| **aa** | a branch | wt | ok | No | alpha-work |
"""


def test_takeover_reads_the_org_row_of_the_newest_table(main, capsys):
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").write_text(NEW_TABLE, encoding="utf-8")
    code, data = run(main, capsys, "takeover", "--org", "job-search-new")
    assert code == 0, data
    assert events(main)[-1]["org"] == "job-search-new"


def test_takeover_refuses_an_org_only_an_older_table_names(main, capsys):
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").write_text(NEW_TABLE, encoding="utf-8")
    code, data = run(main, capsys, "takeover", "--org", "job-search-old")
    assert code == 1 and data["code"] == "board_disagrees"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


def test_takeover_refuses_two_org_rows_in_the_newest_table(main, capsys):
    two = NEW_TABLE.replace("| ff [def456] |", "| **org** (job-search-x) |")
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").write_text(two, encoding="utf-8")
    code, data = run(main, capsys, "takeover", "--org", "job-search-new")
    assert code == 1 and data["code"] == "board_disagrees"


def test_routing_reads_the_owner_row_not_the_board(main, capsys):
    """Q53 (2026-11-28): was test_routing_still_reads_the_workstreams_table. The board's older
    table gives alpha-work to aa; the workstream's Owner row says s1, and the Owner row wins."""
    (main / "output" / "overnight-merge-back" / "SESSIONS.md").write_text(NEW_TABLE, encoding="utf-8")
    (main / "data" / "workstreams" / "alpha-work.md").write_text(
        "# Workstream: alpha-work\n\n| Field | Value |\n|---|---|\n| **Owner** | s1 |\n",
        encoding="utf-8")
    add(main, capsys, "scope", "Ship it?", LEAN)
    code, listed = run(main, capsys, "list", "--json")
    assert listed["open"][0]["route"] == "s1"


def test_newest_org_row_helper():
    assert dw.newest_org_row(NEW_TABLE.splitlines()) == ["**org** (job-search-new) [abc123]"]
    assert dw.newest_org_row(["no table here"]) == []


# --- S6 (overnight-112926): first picks and the shown-ruling clock ---------------------------
# Org 9f 12:3x: last_ruling_at is the latest BLIND ruling, so the 21 shown-lean rulings of 11-28
# were invisible in it. Q54 (Nick, 2026-11-28): every surface withholds the lean until the first
# pick, so a first pick feeds the rung as a BLIND item scored by first_pick_outcome, whatever the
# resolve's lean_shown stamp says. Fable r1 F2: the ruling's own new-direction still reaches the
# new_directions counter.

def with_pick(evs, first="b", first_outcome="correction", unseen=True):
    """Each resolve gets the first pick it would copy, preceded by the sealed picked event that
    carries the --unseen attestation (Fable r2 F1: no picked event, no attestation, not blind)."""
    out = []
    for e in evs:
        if e["type"] == "resolved":
            # picked_before_lean is what 3bda1ea8 wrote; the ladder must ignore it now.
            at_ = (datetime.fromisoformat(e["at"]) - timedelta(minutes=1)).isoformat()
            out.append(dw.sealed({"type": "picked", "id": e["id"], "at": at_, "option": first,
                                  "window": "s", "unseen": unseen}))
            e = dict(e, first_pick=first, first_pick_outcome=first_outcome, picked_before_lean=True)
        out.append(e)
    return out


def test_r2F1_unattested_picks_never_climb():
    evs = with_pick(history(["agree"] * 20, cls="scope", shown=True), first="a",
                    first_outcome="agree", unseen=False)
    c = dw.ladder(evs, now=at(40))["scope"]
    assert c["rung"] == "R1" and c["first_picks"] == 20 and c["first_picks_fed"] == 0


def test_last_shown_ruling_at_is_reported_beside_the_blind_one():
    evs = history(["agree"], cls="scope") + history(["agree"], cls="scope", shown=True, start=2)
    evs[-1]["at"] = (T0 + timedelta(days=3)).isoformat()
    c = dw.ladder(evs, now=at(10))["scope"]
    assert c["last_ruling_at"] == (T0).isoformat()
    assert c["last_shown_ruling_at"] == (T0 + timedelta(days=3)).isoformat()
    assert c["days_since_shown_ruling"] == 7


def test_no_shown_ruling_leaves_the_shown_clock_empty():
    c = dw.ladder(history(["agree"]), now=at(5))["workstream-status"]
    assert c["last_shown_ruling_at"] is None and c["days_since_shown_ruling"] is None


@pytest.mark.parametrize("first_outcome", ["agree", "correction"])
@pytest.mark.parametrize("shown", [True, False])
@pytest.mark.parametrize("outcomes", [["agree"] * 20, ["agree"] * 19 + ["correction"],
                                      ["agree"] * 20 + ["new-direction"], ["amendment", "agree"]])
def test_picks_feed_the_rung_as_blind_items_scored_by_the_pick(shown, outcomes, first_outcome):
    """Q54: was test_picks_leave_the_rung_and_every_other_counter_identical (picks moved nothing).
    Now every picked ruling is a blind item scored by its first pick, not by the ruling's own
    outcome and whatever its lean_shown stamp; new_directions still reads the ruling."""
    n = len(outcomes)
    first = "a" if first_outcome == "agree" else "b"
    c = dw.ladder(with_pick(history(outcomes, shown=shown), first, first_outcome),
                  now=at(40))["workstream-status"]
    assert c["blind_rulings"] == n and c["shown_rulings"] == 0 and c["first_picks_fed"] == n
    assert c["first_picks"] == n and c["new_directions"] == outcomes.count("new-direction")
    if first_outcome == "agree":
        assert c["corrections"] == 0 and c["agreements_since_correction"] == n
        assert c["first_pick_corrections"] == 0 and c["rung"] == ("R2" if n >= 20 else "R1")
    else:
        assert c["corrections"] == n and c["agreements_since_correction"] == 0
        assert c["first_pick_corrections"] == n and c["rung"] == "R1"


def test_twenty_agreeing_picks_climb_though_the_lean_was_shown_at_resolve():
    """Q54: was test_twenty_shown_lean_picks_never_climb. The resolve's lean_shown True comes
    after the pick, so the 20 agreeing picks are 20 blind items and the class climbs."""
    c = dw.ladder(with_pick(history(["agree"] * 20, cls="scope", shown=True), "a", "agree"),
                  now=at(21))["scope"]
    assert c["rung"] == "R2" and c["first_picks"] == 20 and c["shown_rulings"] == 0
    assert c["blind_rulings"] == 20 and c["first_picks_fed"] == 20


def test_the_ruling_outcome_reaches_the_counters_when_a_pick_exists():
    """Fable r1 F2: a matching pick must not hide a new-direction ruling from the counters. Q54:
    the agreeing pick is the blind score, so the rung climbs; new_directions still counts the
    ruling, and a pick that disagreed would reset the rung."""
    evs = with_pick(history(["agree"] * 20 + ["new-direction"]), "a", "agree")
    c = dw.ladder(evs, now=at(30))["workstream-status"]
    assert c["rung"] == "R2" and c["corrections"] == 0 and c["new_directions"] == 1
    assert c["first_pick_corrections"] == 0
    last = with_pick(history(["new-direction"], start=21), "b", "correction")
    last[-1]["at"] = at(20).isoformat()                       # resolved after the 20 agreements
    evs = with_pick(history(["agree"] * 20), "a", "agree") + last
    c = dw.ladder(evs, now=at(30))["workstream-status"]
    assert c["rung"] == "R1" and c["corrections"] == 1 and c["new_directions"] == 1
    assert c["agreements_since_correction"] == 0


def test_a_new_direction_outcome_counts_as_a_correction():
    evs = history(["agree"] * 20 + ["new-direction"])
    c = dw.ladder(evs, now=at(30))["workstream-status"]
    assert c["rung"] == "R1" and c["corrections"] == 1 and c["new_directions"] == 1
