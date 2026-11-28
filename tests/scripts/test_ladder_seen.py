"""The ladder counts what Nick saw (S16 P2, overnight 2026-11-29).

Before: a ruling's shown/blind stamp was set by class when the question was filed. On the real
queue 6 rulings made with the options only were stamped shown and dropped (5 were corrections),
and pre-lean rows that showed "(Recommended)" counted as blind. Now the stamp comes from the
chat-box capture of the FIRST time Nick was asked (tools/ask_capture.py), when there is one.

Whether a correction made after a shown lean demotes the class is Nick's ruling to make (D-1).
Until he rules it sits behind one named switch, SHOWN_CORRECTION_DEMOTES, defaulting to the old
rule (it does not). Both settings are tested. Generic fixtures only (public repo).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import ask_capture as ac  # noqa: E402
import decision_write as dw  # noqa: E402

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def t(day, hour=0):
    return (T0 + timedelta(days=day, hours=hour)).isoformat()


def asked(i, cls="design-shape", shown=True, day=0):
    return {"type": "asked", "id": f"Q{i}", "class": cls, "lean_shown": shown, "at": t(day)}


def resolved(i, outcome, day, shown=True):
    return {"type": "resolved", "id": f"Q{i}", "outcome": outcome, "lean_shown": shown,
            "at": t(day, 2)}


def cap(qtext, labels, answer, day, hour=1, header="H", session="s1"):
    p = {"tool_name": "AskUserQuestion", "session_id": session, "tool_use_id": None,
         "tool_input": {"questions": [{"question": qtext, "header": header,
                                       "options": [{"label": l} for l in labels]}]},
         "tool_response": {"answers": {qtext: answer}}}
    return ac.rows_from(p, source="backfill", at=t(day, hour))[0]


def blind_cap(i, day, answer="b"):
    return cap(f"Q{i}: which?", ["a", "b"], answer, day)


def shown_cap(i, day, answer="a (Recommended)"):
    return cap(f"Q{i}: which?", ["a (Recommended)", "b"], answer, day)


def lad(events, captures=None, **kw):
    return dw.ladder(events, now=T0 + timedelta(days=60), captures=captures, **kw)


# ---------------------------------------------------------------- stamping from the capture
def test_the_switch_exists_and_defaults_to_the_old_rule():
    assert dw.SHOWN_CORRECTION_DEMOTES is False


def test_a_capture_with_no_lean_stamps_a_shown_filed_ruling_blind():
    evs = [asked(1), resolved(1, "correction", 0)]
    c = lad(evs, [blind_cap(1, 0)])["design-shape"]
    assert c["blind_rulings"] == 1 and c["shown_rulings"] == 0
    assert c["corrections"] == 1 and c["stamped_from_capture"] == 1


def test_without_a_capture_the_filed_stamp_stands():
    evs = [asked(1), resolved(1, "correction", 0)]
    c = lad(evs, [])["design-shape"]
    assert c["shown_rulings"] == 1 and c["corrections"] == 0 and c["stamped_from_capture"] == 0


def test_captures_none_is_the_old_behaviour():
    evs = [asked(1), resolved(1, "correction", 0)]
    assert lad(evs) == lad(evs, [])


def test_a_capture_with_a_lean_stamps_a_legacy_row_shown():
    evs = [{"type": "asked", "id": "Q1", "class": "design-shape", "at": t(0)},
           {"type": "resolved", "id": "Q1", "outcome": "agree", "at": t(0, 2)}]
    assert lad(evs)["design-shape"]["blind_rulings"] == 1          # legacy reads blind today
    c = lad(evs, [shown_cap(1, 0)])["design-shape"]
    assert c["shown_rulings"] == 1 and c["blind_rulings"] == 0


def test_the_earliest_capture_wins():
    """Nick saw the lean the first time he was asked; a later options-only re-ask does not
    make him blind again (the Q23/Q24 shape on 11-28)."""
    evs = [asked(1), resolved(1, "correction", 1)]
    caps = [blind_cap(1, 1), shown_cap(1, 0, answer="b")]          # file order is not time order
    c = lad(evs, caps)["design-shape"]
    assert c["shown_rulings"] == 1 and c["blind_rulings"] == 0


def test_a_capture_naming_two_questions_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    two = cap("Q1 and Q2: which?", ["a", "b"], "b", 0)
    assert lad(evs, [two])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_before_the_question_was_filed_is_not_used():
    evs = [asked(1, day=1), resolved(1, "correction", 1)]
    early = cap("Q1: which?", ["a", "b"], "b", 0)
    assert lad(evs, [early])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_after_the_ruling_was_resolved_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    late = cap("Q1: which?", ["a", "b"], "b", 0, hour=3)
    assert lad(evs, [late])["design-shape"]["stamped_from_capture"] == 0


def test_an_unanswered_capture_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    p = {"tool_name": "AskUserQuestion", "session_id": "s", "tool_input": {"questions": [
        {"question": "Q1: which?", "options": [{"label": "a"}, {"label": "b"}]}]},
         "tool_response": {"answers": {}}}
    none = ac.rows_from(p, source="backfill", at=t(0, 1))[0]
    assert lad(evs, [none])["design-shape"]["stamped_from_capture"] == 0


def test_an_edited_capture_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    row = dict(blind_cap(1, 0), shown_lean=None, outcome="unscored", answer="a")
    assert lad(evs, [row])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_matches_only_its_own_question():
    evs = [asked(1), resolved(1, "correction", 0), asked(2), resolved(2, "agree", 0)]
    c = lad(evs, [blind_cap(1, 0)])["design-shape"]
    assert c["stamped_from_capture"] == 1 and c["blind_rulings"] == 1 and c["shown_rulings"] == 1


# ---------------------------------------------------------------- shown corrections never vanish
def test_shown_corrections_are_counted():
    evs = [asked(1), resolved(1, "correction", 0), asked(2), resolved(2, "agree", 1),
           asked(3), resolved(3, "new-direction", 2)]
    c = lad(evs)["design-shape"]
    assert c["shown_corrections"] == 2 and c["corrections"] == 0


def twenty_blind_then_a_shown_correction():
    evs = []
    for i in range(1, 21):
        evs += [asked(i, shown=False, day=i), resolved(i, "agree", i, shown=False)]
    return evs + [asked(99, day=30), resolved(99, "correction", 30)]


def test_default_a_shown_correction_does_not_demote():
    c = lad(twenty_blind_then_a_shown_correction())["design-shape"]
    assert c["rung"] == "R2" and c["corrections"] == 0 and c["shown_corrections"] == 1
    assert c["agreements_since_correction"] == 20


def test_switch_on_a_shown_correction_demotes_and_resets():
    c = lad(twenty_blind_then_a_shown_correction(), shown_correction_demotes=True)["design-shape"]
    assert c["rung"] == "R1" and c["corrections"] == 1 and c["shown_corrections"] == 1
    assert c["agreements_since_correction"] == 0 and c["last_sample_at"] is None


def test_switch_on_shown_agreements_still_never_climb():
    evs = []
    for i in range(1, 31):
        evs += [asked(i, day=i), resolved(i, "agree", i)]
    c = lad(evs, shown_correction_demotes=True)["design-shape"]
    assert c["rung"] == "R1" and c["agreements_since_correction"] == 0


def test_switch_on_shown_correction_counts_once():
    evs = [asked(1), resolved(1, "correction", 0)]
    c = lad(evs, shown_correction_demotes=True)["design-shape"]
    assert c["corrections"] == 1 and c["shown_corrections"] == 1 and c["shown_rulings"] == 1


# ---------------------------------------------------------------- check and the morning page
@pytest.fixture
def main(tmp_path):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    (root / "data" / "workstreams").mkdir(parents=True)
    (root / "data" / "workstreams" / "orchestration.md").write_text("# org\n", encoding="utf-8")
    return root


def write_queue(root, evs, captures):
    rm = root / "data" / "run-manifest"
    rm.mkdir(parents=True, exist_ok=True)
    (rm / "questions.jsonl").write_text("".join(json.dumps(e) + "\n" for e in evs))
    (rm / "asks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in captures))


def test_queue_ladder_reads_the_main_checkouts_asks_ledger(main):
    write_queue(main, [asked(1), resolved(1, "correction", 0)], [blind_cap(1, 0)])
    p = dw.paths(main)
    assert p["asks"] == main / "data" / "run-manifest" / "asks.jsonl"
    c = dw.queue_ladder(p, dw.load_events(p["questions"]))["design-shape"]
    assert c["corrections"] == 1 and c["stamped_from_capture"] == 1


def test_queue_ladder_without_an_asks_ledger_is_the_old_ladder(main):
    evs = [asked(1), resolved(1, "correction", 0)]
    write_queue(main, evs, [])
    (main / "data" / "run-manifest" / "asks.jsonl").unlink()
    p = dw.paths(main)
    assert dw.queue_ladder(p, evs) == dw.ladder(evs)


def test_queue_ladder_skips_a_corrupt_asks_line(main):
    evs = [asked(1), resolved(1, "correction", 0)]
    write_queue(main, evs, [blind_cap(1, 0)])
    with open(main / "data" / "run-manifest" / "asks.jsonl", "a") as f:
        f.write("not json\n")
    c = dw.queue_ladder(dw.paths(main), evs)["design-shape"]
    assert c["stamped_from_capture"] == 1


def test_check_uses_the_captures(main, capsys):
    """check's ladder and the morning page's must agree: both go through queue_ladder."""
    res = dict(resolved(1, "correction", 0), file="data/workstreams/orchestration.md", line_hash="x")
    evs = [dw.sealed(e) for e in (asked(1), res)]
    write_queue(main, evs, [blind_cap(1, 0)])
    dw.main(["--repo-root", str(main), "check"])
    data = json.loads(capsys.readouterr().out)
    c = data["ladder"]["design-shape"]
    assert c["corrections"] == 1 and c["stamped_from_capture"] == 1


def test_morning_page_ladder_uses_the_captures(main):
    import morning_page as mp
    evs = [dw.sealed(e) for e in (asked(1), resolved(1, "correction", 0))]
    write_queue(main, evs, [blind_cap(1, 0)])
    v = mp.decisions_waiting(main)
    assert v["ladder_error"] is None, v
    assert v["ladder"]["design-shape"]["stamped_from_capture"] == 1


def test_morning_page_line_names_shown_corrections():
    import morning_page as mp
    c = lad([asked(1), resolved(1, "correction", 0)])["design-shape"]
    line = mp._ladder_line("design-shape", c)
    assert "1 shown-lean correction" in line
