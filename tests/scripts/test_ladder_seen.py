"""The ladder counts what the owner saw (S16 P2, overnight 2026-11-29).

Before: a ruling's shown/blind stamp was set by class when the question was filed, and pre-lean
rows that showed "(Recommended)" counted as blind. Now a chat-box capture (tools/ask_capture.py)
that SHOWED a lean upgrades the ruling to shown. A capture with no marker is NOT proof the owner was
blind (list, takeover, NEEDS-NICK and the morning page still print leans; Fable r1 F1, P0), so
it is counted (bare_first_asks) and never moves a rung, like S6's first picks, until P3 hides the
lean on every surface.

Whether a correction made after a shown lean demotes the class is the owner's ruling to make (D-1).
Until the owner rules it sits behind one named switch, SHOWN_CORRECTION_DEMOTES, defaulting to the old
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


def test_a_bare_capture_never_makes_a_shown_filed_ruling_blind():
    """Fable r1 F1 (P0): 20 shown-filed agreements asked bare in the chat box must not climb."""
    evs, caps = [], []
    for i in range(1, 21):
        evs += [asked(i, day=i), resolved(i, "agree", i)]
        caps.append(blind_cap(i, i))
    c = lad(evs, caps)["design-shape"]
    assert c["rung"] == "R1" and c["shown_rulings"] == 20 and c["blind_rulings"] == 0
    assert c["bare_first_asks"] == 20 and c["agreements_since_correction"] == 0


def test_a_bare_capture_correction_is_counted_and_moves_nothing():
    evs = [asked(1), resolved(1, "correction", 0)]
    c = lad(evs, [blind_cap(1, 0)])["design-shape"]
    assert c["shown_rulings"] == 1 and c["corrections"] == 0 and c["shown_corrections"] == 1
    assert c["bare_first_asks"] == 1 and c["bare_first_ask_corrections"] == 1
    assert c["stamped_from_capture"] == 1 and c["shown_from_capture"] == 0


def test_a_bare_capture_on_a_legacy_row_leaves_it_as_filed():
    evs = [{"type": "asked", "id": "Q1", "class": "design-shape", "at": t(0)},
           {"type": "resolved", "id": "Q1", "outcome": "agree", "at": t(0, 2)}]
    c = lad(evs, [blind_cap(1, 0, answer="a")])["design-shape"]
    assert c["blind_rulings"] == 1 and c["bare_first_asks"] == 1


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
    assert c["shown_rulings"] == 1 and c["blind_rulings"] == 0 and c["shown_from_capture"] == 1


def legacy(i, outcome, day):
    return [{"type": "asked", "id": f"Q{i}", "class": "design-shape", "at": t(day)},
            {"type": "resolved", "id": f"Q{i}", "outcome": outcome, "at": t(day, 2)}]


def test_a_shown_capture_wins_over_a_later_bare_reask():
    """The owner saw the lean once; an options-only re-ask does not make them blind again (Q23/Q24)."""
    evs = legacy(1, "correction", 1)
    for caps in ([blind_cap(1, 1), shown_cap(1, 1, answer="b")],
                 [shown_cap(1, 1, answer="b"), blind_cap(1, 1)]):
        c = lad(evs, caps)["design-shape"]
        assert c["shown_rulings"] == 1 and c["blind_rulings"] == 0


def test_a_shown_capture_before_filing_still_counts():
    """Fable r1 F2: asking first and filing later is the common order; shown evidence counts at
    any time up to the resolve."""
    evs = legacy(1, "agree", 1)
    c = lad(evs, [shown_cap(1, 0, answer="a (Recommended)")])["design-shape"]
    assert c["shown_rulings"] == 1 and c["shown_from_capture"] == 1


def test_a_capture_naming_two_questions_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    two = cap("Q1 and Q2: which?", ["a", "b"], "b", 0)
    assert lad(evs, [two])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_citing_another_question_uses_its_own_id():
    """Grok r1 F2: "Q51: ... (see Q23)" headed Q51 is Q51's capture."""
    evs = legacy(51, "correction", 0)
    by_header = cap("Profile or config? (see Q23)", ["a (Recommended)", "b"], "b", 0, header="Q51")
    by_text = cap("Q51: profile or config? (see Q23)", ["a (Recommended)", "b"], "b", 0)
    for c in (by_header, by_text):
        assert dw.primary_qid(c) == "Q51"
        assert lad(evs, [c])["design-shape"]["shown_from_capture"] == 1
    assert dw.primary_qid(cap("Which?", ["a", "b"], "a", 0, header="Q1 or Q2")) is None


def test_a_bare_capture_before_the_question_was_filed_is_not_used():
    evs = [asked(1, day=1), resolved(1, "correction", 1)]
    early = cap("Q1: which?", ["a", "b"], "b", 0)
    assert lad(evs, [early])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_after_the_ruling_was_resolved_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    for late in (cap("Q1: which?", ["a", "b"], "b", 0, hour=3),
                 cap("Q1: which?", ["a (Recommended)", "b"], "b", 0, hour=3)):
        assert lad(evs, [late])["design-shape"]["stamped_from_capture"] == 0


def test_times_compare_as_instants_not_strings():
    """Grok r1 F3: a transcript ".000Z" time in the same second as a "+00:00" resolve is inside."""
    evs = [{"type": "asked", "id": "Q1", "class": "design-shape", "at": "2026-01-01T00:00:00+00:00"},
           {"type": "resolved", "id": "Q1", "outcome": "agree", "at": "2026-01-01T00:02:00+00:00"}]
    c = dict(cap("Q1: which?", ["a (Recommended)", "b"], "a (Recommended)", 0),
             at="2026-01-01T00:02:00.000Z")
    c = dw.sealed({k: v for k, v in c.items() if k != "record_hash"})
    assert dw.seen_stamps(evs, [c]) == {"Q1": "shown"}
    bad = dw.sealed({k: v for k, v in dict(c, at="yesterday").items() if k != "record_hash"})
    assert dw.seen_stamps(evs, [bad]) == {}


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
    assert c["stamped_from_capture"] == 1 and c["bare_first_asks"] == 1 and c["shown_rulings"] == 2


# ---------------------------------------------------------------- shown corrections never vanish
def test_shown_corrections_are_counted():
    evs = [asked(1), resolved(1, "correction", 0), asked(2), resolved(2, "agree", 1),
           asked(3), resolved(3, "new-direction", 2)]
    c = lad(evs)["design-shape"]
    assert c["shown_corrections"] == 2 and c["corrections"] == 0


def test_with_no_captures_the_ladder_is_the_pre_change_ladder():
    """Fable r1 F7: pinned to the pre-change function's output (c043d8ed's ladder, run on this
    history on 2026-11-28), plus only the new counters at zero."""
    seq = [("agree", False), ("agree", False), ("amendment", False), ("correction", False),
           ("agree", False), ("agree", True), ("correction", True), ("new-direction", False)]
    evs = []
    for n, (o, sh) in enumerate(seq, 1):
        evs += [asked(n, shown=sh, day=n), resolved(n, o, n, shown=sh)]
    old = {"agreements_since_correction": 0, "amendments": 1, "blind_rulings": 6, "climb_at": 20,
           "corrections": 2, "days_since_ruling": 51, "days_since_sample": None,
           "days_since_shown_ruling": 52, "first_pick_corrections": 0, "first_picks": 0,
           "lapsed": False, "last_ruling_at": "2026-01-09T02:00:00+00:00", "last_sample_at": None,
           "last_shown_ruling_at": "2026-01-08T02:00:00+00:00", "new_directions": 1, "rung": "R1",
           "shown_rulings": 2}
    new = {"shown_corrections": 1, "stamped_from_capture": 0, "shown_from_capture": 0,
           "bare_first_asks": 0, "bare_first_ask_corrections": 0,
           "first_picks_fed": 0}          # Q54 counter: no pick in this history, so zero
    for caps in (None, []):
        assert lad(evs, caps) == {"design-shape": {**old, **new}}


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
    write_queue(main, legacy(1, "correction", 0), [shown_cap(1, 0, answer="b")])
    p = dw.paths(main)
    assert p["asks"] == main / "data" / "run-manifest" / "asks.jsonl"
    c = dw.queue_ladder(p, dw.load_events(p["questions"]))["design-shape"]
    assert c["shown_from_capture"] == 1 and c["shown_corrections"] == 1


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


def test_check_lists_unreadable_and_edited_asks_rows_without_failing(main, capsys):
    """Fable r1 F6: a corrupt or edited capture changes no stamp silently; check names it under
    asks_problems (not `problems`, so check's exit code is unchanged)."""
    res = dict(resolved(1, "correction", 0), file="data/workstreams/orchestration.md", line_hash="x")
    evs = [dw.sealed(e) for e in (asked(1), res)]
    edited = dict(blind_cap(1, 0), answer="a")
    write_queue(main, evs, [edited])
    with open(main / "data" / "run-manifest" / "asks.jsonl", "a") as f:
        f.write("not json\n")
    dw.main(["--repo-root", str(main), "check"])
    data = json.loads(capsys.readouterr().out)
    assert len(data["asks_problems"]) == 2
    assert not any("asks" in x for x in data["problems"])


def test_check_uses_the_captures(main, capsys):
    """check's ladder and the morning page's must agree: both go through queue_ladder."""
    res = dict(resolved(1, "correction", 0), file="data/workstreams/orchestration.md", line_hash="x")
    evs = [dw.sealed(e) for e in (asked(1), res)]
    write_queue(main, evs, [blind_cap(1, 0)])
    dw.main(["--repo-root", str(main), "check"])
    data = json.loads(capsys.readouterr().out)
    c = data["ladder"]["design-shape"]
    assert c["bare_first_ask_corrections"] == 1 and c["stamped_from_capture"] == 1


def test_check_and_the_morning_page_print_the_same_ladder(main, capsys):
    """Grok r1 F4: the two surfaces compared directly, not each on its own."""
    import morning_page as mp
    res = dict(resolved(1, "correction", 0), file="data/workstreams/orchestration.md", line_hash="x")
    res2 = dict(legacy(2, "agree", 0)[1], file="data/workstreams/orchestration.md", line_hash="y")
    evs = [dw.sealed(e) for e in (asked(1), res, legacy(2, "agree", 0)[0], res2)]
    write_queue(main, evs, [blind_cap(1, 0), shown_cap(2, 0)])
    dw.main(["--repo-root", str(main), "check"])
    from_check = json.loads(capsys.readouterr().out)["ladder"]
    from_page = mp.decisions_waiting(main)["ladder"]
    for c in (*from_check.values(), *from_page.values()):     # day counts move with the clock
        c.pop("days_since_ruling", None), c.pop("days_since_shown_ruling", None)
    assert from_check == from_page
    assert from_check["design-shape"]["shown_from_capture"] == 1
    assert from_check["design-shape"]["bare_first_asks"] == 1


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


# ---------------------------------------------------------------- predicted mutation survivors
def test_a_row_that_is_not_an_ask_is_not_used():
    evs = [asked(1), resolved(1, "correction", 0)]
    other = dw.sealed(dict({k: v for k, v in blind_cap(1, 0).items() if k != "record_hash"}, type="note"))
    assert lad(evs, [other, "x", None])["design-shape"]["stamped_from_capture"] == 0


def test_a_capture_of_a_question_still_open_is_ignored_without_error():
    evs = [asked(1), resolved(1, "agree", 0), asked(2)]
    c = lad(evs, [blind_cap(2, 0), blind_cap(1, 0)])["design-shape"]
    assert c["stamped_from_capture"] == 1
    assert dw.seen_stamps(evs, [blind_cap(2, 0)]) == {}


def test_a_capture_for_an_unknown_question_is_ignored():
    evs = [asked(1), resolved(1, "agree", 0)]
    assert dw.seen_stamps(evs, [blind_cap(7, 0)]) == {}


def test_a_capture_at_the_filing_and_resolve_instants_counts():
    evs = [asked(1), resolved(1, "correction", 0)]
    at_filing = cap("Q1: which?", ["a", "b"], "b", 0, hour=0)
    at_resolve = cap("Q1: which?", ["a (Recommended)", "b"], "b", 0, hour=2, session="s2")
    assert dw.seen_stamps(evs, [at_filing]) == {"Q1": "bare"}
    assert dw.seen_stamps(evs, [at_resolve]) == {"Q1": "shown"}


def test_queue_ladder_without_an_asks_path_is_the_old_ladder():
    evs = [asked(1), resolved(1, "correction", 0)]
    assert dw.queue_ladder({"main": Path(".")}, evs) == dw.ladder(evs)


def test_morning_page_pluralises_shown_corrections_and_checks_the_field():
    import morning_page as mp
    evs = [asked(1), resolved(1, "correction", 0), asked(2), resolved(2, "correction", 1)]
    c = lad(evs)["design-shape"]
    assert "2 shown-lean corrections" in mp._ladder_line("design-shape", c)
    ok, err = mp.checked_ladder({"ladder": {"design-shape": c}})
    assert err is None
    bad, err = mp.checked_ladder({"ladder": {"design-shape": dict(c, shown_corrections="2")}})
    assert bad is None and "invalid" in err


# ---------------------------------------------------------------- predicted survivors, round-1 code
def test_a_time_with_no_zone_is_read_as_utc():
    evs = legacy(1, "agree", 0)
    c = dw.sealed({k: v for k, v in dict(shown_cap(1, 0), at="2026-01-01T01:00:00").items()
                   if k != "record_hash"})
    assert dw.seen_stamps(evs, [c]) == {"Q1": "shown"}
    late = dw.sealed({k: v for k, v in dict(shown_cap(1, 0), at="2026-01-01T03:00:00").items()
                      if k != "record_hash"})
    assert dw.seen_stamps(evs, [late]) == {}


def test_an_unreadable_resolve_time_uses_no_capture():
    evs = [asked(1), dict(resolved(1, "agree", 0), at="soon")]
    assert dw.seen_stamps(evs, [shown_cap(1, 0), blind_cap(1, 0)]) == {}


def test_an_unreadable_filing_time_blocks_bare_but_not_shown_evidence():
    evs = [dict(asked(1), at="earlier"), resolved(1, "agree", 0)]
    assert dw.seen_stamps(evs, [blind_cap(1, 0)]) == {}
    assert dw.seen_stamps(evs, [shown_cap(1, 0)]) == {"Q1": "shown"}


def test_the_header_id_wins_over_a_leading_id():
    assert dw.primary_qid({"header": "Q5", "question": "Q6: which?", "qids": ["Q5", "Q6"]}) == "Q5"
    assert dw.primary_qid({"header": "", "question": "Q6: which? (see Q5)", "qids": ["Q5", "Q6"]}) == "Q6"
    assert dw.primary_qid({"header": None, "question": None, "qids": ["Q9"]}) == "Q9"
    assert dw.primary_qid({"header": "", "question": "which?", "qids": []}) is None


def test_asks_problems_without_an_asks_path_is_empty_and_names_an_edited_row(main):
    assert dw.asks_problems({"main": main}) == []
    write_queue(main, [], [dict(blind_cap(1, 0), answer="a")])
    probs = dw.asks_problems(dw.paths(main))
    assert len(probs) == 1 and "edited outside the tool" in probs[0]


def test_a_bare_correction_on_a_legacy_row_is_both_a_blind_and_a_bare_correction():
    c = lad(legacy(1, "correction", 0), [blind_cap(1, 0)])["design-shape"]
    assert c["corrections"] == 1 and c["bare_first_ask_corrections"] == 1 and c["blind_rulings"] == 1


def test_a_bare_agreement_is_not_a_bare_correction():
    c = lad([asked(1), resolved(1, "agree", 0)], [blind_cap(1, 0, answer="a")])["design-shape"]
    assert c["bare_first_asks"] == 1 and c["bare_first_ask_corrections"] == 0


def test_a_shown_capture_on_a_shown_filed_ruling_is_not_an_upgrade():
    c = lad([asked(1), resolved(1, "agree", 0)], [shown_cap(1, 0)])["design-shape"]
    assert c["shown_from_capture"] == 0 and c["stamped_from_capture"] == 1 and c["shown_rulings"] == 1


# ---------------------------------------------------------------- S6 mutation survivors (11-29)
def untied_cap(qtext, labels, answer, day, hour=1):
    """A sealed capture with no Q id anywhere: tied to its question only by text or options."""
    return cap(qtext, labels, answer, day, hour=hour)


def test_an_option_given_as_text_only_ties_an_untied_capture():
    """Kills decision_write.py:1154 IF_FALSE and :1155 DROP_CALL (option text key never added)."""
    c = {"question": "", "options": ["owner row", "the board"]}
    q = {"question": "other words", "options": ["a: owner row", "b: the board"]}
    assert dw.untied_capture_matches(c, q) is True


def test_options_without_a_letter_prefix_still_tie_an_untied_capture():
    """Kills decision_write.py:1154 IF_TRUE (m.group on a non-match raises)."""
    c = {"question": "", "options": ["owner row", "the board"]}
    q = {"question": "other words", "options": ["owner row", "the board"]}
    assert dw.untied_capture_matches(c, q) is True


def test_the_same_question_text_ties_an_untied_capture_with_no_options():
    """Kills decision_write.py:1164 IF_FALSE (question-text tie skipped)."""
    c = {"question": "Which way should routing go? (lean)", "options": []}
    q = {"question": "which way should routing go?", "options": ["a: x", "b: y"]}
    assert dw.untied_capture_matches(c, q) is True


def test_first_shown_capture_ignores_a_tied_capture_that_showed_no_lean():
    """Kills decision_write.py:1178 IF_TRUE (a bare capture recorded as shown)."""
    evs = [asked(1), resolved(1, "agree", 0)]
    assert dw.first_shown_capture(evs, [blind_cap(1, 0)]) == {}


def test_first_shown_capture_keeps_the_earliest_tied_capture():
    """Kills decision_write.py:1178 NEGATE_CMP .2 (a later capture overwrites the earlier)."""
    evs = [asked(1), resolved(1, "agree", 0)]
    early = cap("Q1: which?", ["a (Recommended)", "b"], "a (Recommended)", 0, hour=0)
    late = cap("Q1: which?", ["a (Recommended)", "b"], "a (Recommended)", 0, hour=1)
    assert dw.first_shown_capture(evs, [early, late]) == {"Q1": dw._instant(t(0, 0))}


def test_first_shown_capture_skips_an_untied_capture_with_an_unreadable_time():
    """Kills decision_write.py:1186 IF_FALSE and :1187 DROP_CONTINUE (a None instant recorded)."""
    evs = [{**asked(1), "question": "which way?", "options": ["a: x", "b: y"]},
           resolved(1, "agree", 0)]
    c = untied_cap("which way?", ["x (Recommended)", "y"], "x (Recommended)", 0)
    c = dw.sealed(dict({k: v for k, v in c.items() if k != "record_hash"}, at="not a time"))
    assert dw.first_shown_capture(evs, [c]) == {}


def test_first_shown_capture_keeps_the_earliest_untied_capture():
    """Kills decision_write.py:1189 NEGATE_CMP .2 (a later untied capture overwrites the earlier)."""
    evs = [{**asked(1), "question": "which way?", "options": ["a: x", "b: y"]},
           resolved(1, "agree", 0)]
    early = untied_cap("which way?", ["x (Recommended)", "y"], "x (Recommended)", 0, hour=0)
    late = untied_cap("which way?", ["x (Recommended)", "y"], "x (Recommended)", 0, hour=1)
    assert dw.first_shown_capture(evs, [early, late]) == {"Q1": dw._instant(t(0, 0))}


@pytest.mark.parametrize("e", [{"id": "Q1", "first_pick": None, "first_pick_outcome": "agree"},
                               {"id": "Q1", "first_pick": "a", "first_pick_outcome": "amendment"}])
def test_blind_pick_is_false_without_a_scored_first_pick(e):
    """Kills decision_write.py:1201 IF_FALSE and :1202 RETURN_NONE (returns True or None)."""
    pick_at = {"Q1": dw._instant(t(0))}
    assert dw.blind_pick(e, pick_at, {}, {"Q1": True}) is False
