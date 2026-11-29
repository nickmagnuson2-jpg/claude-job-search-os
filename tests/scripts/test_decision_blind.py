"""`decision_write add --blind`: a question asked with NO lean, for any class (S26, overnight
2026-11-29).

Before: only a class in BLIND_CLASSES (workstream-status) could be asked without a lean; every
other class refused with lean_required. So a design question the owner wanted asked "blind,
options only" could either not be filed, or be filed under the wrong class and count in that
class's R1 measure. Now --blind stores no lean on any class and keeps the class as given; every
reader of the queue (ladder, list, show, pick, resolve, the morning page) already treats
lean_shown False as blind, and these tests pin each one. A question whose lean was already shown
can never be re-asked blind. Generic fixtures only (public repo).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import ask_capture as ac  # noqa: E402
import decision_write as dw  # noqa: E402
import morning_page  # noqa: E402

BOARD = """# Sessions board

| Session | Owns now | Worktree | Status | Waiting on Nick? | Workstreams |
|---|---|---|---|---|---|
| **org** (job-search-zz) | landing order | none | ok | No | - |
| **aa** | a branch | wt | ok | No | alpha-work |
"""
CONTEXT = ["--rests-on", "data/facts.md:2", "--if-nothing", "the owner waits a day",
           "--group", "policy"]
LEAN = ["--lean", "a: the data favors it"]
QUESTION = "Which shape should the widget take?"
WS_HEADER = """# Workstream: alpha-work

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
  {
    "date": "2026-11-20",
    "action": "An existing next item already in the block",
    "done_when": "a dated section says it is done"
  }
]
```
"""


@pytest.fixture
def main(tmp_path):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "alpha-work.md").write_text("# Workstream: alpha-work\n", encoding="utf-8")
    (root / "data" / "facts.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    board = root / "output" / "overnight-merge-back"
    board.mkdir(parents=True)
    (board / "SESSIONS.md").write_text(BOARD, encoding="utf-8")
    return root


def run(root, capsys, *argv):
    code = dw.main(["--repo-root", str(root), *argv])
    out, err = capsys.readouterr()
    try:
        data = json.loads(out) if out.strip() else None
    except ValueError:
        data = None
    return code, data, out + err


def add(root, capsys, *extra, cls="design-shape", question=QUESTION, predict="a"):
    return run(root, capsys, "add", "--owner", "alpha-work", "--class", cls,
               "--question", question, "--option", "a: round", "--option", "b: square",
               "--acts", "the owner builds it", "--predict", predict, "--predict-reason", "r",
               *CONTEXT, *extra)


def rule_and_resolve(root, capsys, qid, option, agree=True):
    f = root / "data" / "workstreams" / "alpha-work.md"
    f.write_text(f.read_text(encoding="utf-8")
                 + f"\nRULING {qid} | option: {option} | reason: because | window: aa\n",
                 encoding="utf-8")
    args = ["resolve", qid] + (["--same-reason"] if agree else ["--why", "a test correction"])
    return run(root, capsys, *args)


def events(root):
    p = root / "data" / "run-manifest" / "questions.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def asked(root, qid):
    return next(e for e in events(root) if e.get("type") == "asked" and e["id"] == qid)


def ladder_of(root, capsys, cls="design-shape"):
    code, data, out = run(root, capsys, "check")
    assert code == 0, out
    return data["ladder"][cls]


# ---------------------------------------------------------------- add
def test_a_blind_add_of_a_design_class_stores_no_lean_and_keeps_the_class(main, capsys):
    code, data, out = add(main, capsys, "--blind")
    assert code == 0, out
    q = asked(main, "Q1")
    assert q["class"] == "design-shape"
    assert q["lean"] is None and q["lean_label"] is None
    assert q["lean_shown"] is False
    assert q["rests_on"] == ["data/facts.md:2"] and q["group"] == "policy"
    assert data["question"]["lean"] is None and data["question"]["lean_shown"] is False


@pytest.mark.parametrize("cls", ["scope", "finding-rule", "guarded-edit", "fact-check"])
def test_blind_works_on_any_class(main, capsys, cls):
    code, _, out = add(main, capsys, "--blind", cls=cls)
    assert code == 0, out
    q = asked(main, "Q1")
    assert q["class"] == cls and q["lean_shown"] is False and q["lean"] is None


def test_without_the_flag_the_lean_is_still_required(main, capsys):
    code, data, _ = add(main, capsys)
    assert code == 1 and data["code"] == "lean_required"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


def test_the_flag_with_a_lean_is_refused(main, capsys):
    code, data, _ = add(main, capsys, "--blind", *LEAN)
    assert code == 1 and data["code"] == "lean_on_blind_class"
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


def test_a_blind_class_still_refuses_a_lean_without_the_flag(main, capsys):
    code, data, _ = add(main, capsys, *LEAN, cls="workstream-status")
    assert code == 1 and data["code"] == "lean_on_blind_class"


def test_the_flag_on_a_blind_class_is_a_no_op(main, capsys):
    code, _, out = add(main, capsys, "--blind", cls="workstream-status")
    assert code == 0, out
    with_flag = asked(main, "Q1")
    code, _, out = add(main, capsys, cls="workstream-status", question="Another status question?")
    assert code == 0, out
    without = asked(main, "Q2")
    keys = ("lean", "lean_label", "lean_shown", "class", "rests_on", "group")
    assert {k: with_flag[k] for k in keys} == {k: without[k] for k in keys}


def test_a_dry_run_blind_add_writes_nothing(main, capsys):
    code, data, out = add(main, capsys, "--blind", "--dry-run")
    assert code == 0, out
    assert data["dry_run"] is True and data["question"]["lean_shown"] is False
    assert not (main / "data" / "run-manifest" / "questions.jsonl").exists()


# ---------------------------------------------------------------- a shown lean is never made blind
def test_a_resolved_question_whose_lean_was_shown_cannot_be_re_asked_blind(main, capsys):
    assert add(main, capsys, *LEAN)[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    code, data, _ = add(main, capsys, "--blind")
    assert code == 1 and data["code"] == "lean_already_shown"
    assert data.get("existing") == "Q1"
    assert [e["type"] for e in events(main)].count("asked") == 1


@pytest.mark.parametrize("variant", ["  which SHAPE should   the widget take?  ",
                                     "WHICH shape\tshould the widget TAKE?"])
def test_the_shown_lean_match_ignores_case_and_whitespace(main, capsys, variant):
    assert add(main, capsys, *LEAN)[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    code, data, _ = add(main, capsys, "--blind", question=variant)
    assert code == 1 and data["code"] == "lean_already_shown"


def test_an_open_question_whose_lean_was_shown_cannot_be_re_asked_blind(main, capsys):
    assert add(main, capsys, *LEAN)[0] == 0
    code, data, _ = add(main, capsys, "--blind")
    assert code == 1 and data["code"] in ("lean_already_shown", "duplicate_question")
    assert [e["type"] for e in events(main)].count("asked") == 1


def test_the_shown_lean_match_is_per_owner(main, capsys):
    (main / "data" / "workstreams" / "beta-work.md").write_text("# Workstream: beta-work\n",
                                                                 encoding="utf-8")
    assert add(main, capsys, *LEAN)[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    code, _, out = run(main, capsys, "add", "--owner", "beta-work", "--class", "design-shape",
                       "--question", QUESTION, "--option", "a: round", "--option", "b: square",
                       "--acts", "x", "--predict", "a", "--predict-reason", "r", *CONTEXT, "--blind")
    assert code == 0, out


def test_a_blind_question_resolved_can_be_re_asked_blind(main, capsys):
    """Only a SHOWN lean blocks: re-asking a blind question blind shows nothing new."""
    assert add(main, capsys, "--blind")[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    code, _, out = add(main, capsys, "--blind")
    assert code == 0, out


def test_a_hand_flipped_blind_stamp_is_caught(main, capsys):
    """No command flips a row to blind; a hand edit breaks the record hash."""
    assert add(main, capsys, *LEAN)[0] == 0
    p = main / "data" / "run-manifest" / "questions.jsonl"
    rows = events(main)
    rows[0]["lean_shown"] = False
    rows[0]["lean"] = rows[0]["lean_label"] = None
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    code, data, _ = run(main, capsys, "check")
    assert code == 1 and any("edited outside the tool" in x for x in data["problems"])
    code, data, _ = rule_and_resolve(main, capsys, "Q1", "a")
    assert code == 1 and data["code"] == "question_record_edited"


def test_a_capture_that_showed_a_lean_makes_a_blind_row_count_shown(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    payload = {"tool_name": "AskUserQuestion", "session_id": "s1", "tool_use_id": None,
               "tool_input": {"questions": [{"question": "Q1: which shape?", "header": "Q1",
                                             "options": [{"label": "a (Recommended)"},
                                                         {"label": "b"}]}]},
               "tool_response": {"answers": {"Q1: which shape?": "a (Recommended)"}}}
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    row = ac.rows_from(payload, source="backfill", at=at)[0]
    (main / "data" / "run-manifest" / "asks.jsonl").write_text(json.dumps(row) + "\n",
                                                               encoding="utf-8")
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    c = ladder_of(main, capsys)
    assert c["shown_rulings"] == 1 and c["blind_rulings"] == 0
    assert c["shown_from_capture"] == 1


# ---------------------------------------------------------------- the ladder
def test_a_blind_agreement_counts_as_a_blind_ruling_of_its_own_class(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    res = next(e for e in events(main) if e["type"] == "resolved")
    assert res["lean_shown"] is False and res["lean_label"] is None
    code, data, _ = run(main, capsys, "check")
    assert code == 0
    assert set(data["ladder"]) == {"design-shape"}
    c = data["ladder"]["design-shape"]
    assert c["blind_rulings"] == 1 and c["shown_rulings"] == 0
    assert c["agreements_since_correction"] == 1 and c["corrections"] == 0
    assert c["last_ruling_at"] == res["at"] and c["last_shown_ruling_at"] is None


def test_a_blind_correction_demotes_its_class(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    assert add(main, capsys, "--blind", question="A second shape question?")[0] == 0
    code, _, out = rule_and_resolve(main, capsys, "Q2", "b", agree=False)
    assert code == 0, out
    c = ladder_of(main, capsys)
    assert c["blind_rulings"] == 2 and c["corrections"] == 1
    assert c["agreements_since_correction"] == 0 and c["rung"] == "R1"
    assert c["shown_corrections"] == 0


def test_a_shown_and_a_blind_ruling_of_one_class_are_counted_apart(main, capsys):
    assert add(main, capsys, *LEAN)[0] == 0
    assert rule_and_resolve(main, capsys, "Q1", "a")[0] == 0
    assert add(main, capsys, "--blind", question="A second shape question?")[0] == 0
    assert rule_and_resolve(main, capsys, "Q2", "a")[0] == 0
    c = ladder_of(main, capsys)
    assert c["blind_rulings"] == 1 and c["shown_rulings"] == 1
    assert c["agreements_since_correction"] == 1


def test_blind_rulings_climb_at_the_bar(main, capsys):
    for i in range(1, dw.CLIMB_AT + 1):
        assert add(main, capsys, "--blind", question=f"Shape question number {i}?")[0] == 0
        assert rule_and_resolve(main, capsys, f"Q{i}", "a")[0] == 0
    c = ladder_of(main, capsys)
    assert c["blind_rulings"] == dw.CLIMB_AT and c["rung"] == "R2"


# ---------------------------------------------------------------- listing, show, pick, page
def test_list_json_and_the_morning_page_show_no_lean(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    code, data, _ = run(main, capsys, "list", "--json")
    assert code == 0
    (q,) = data["open"]
    assert q["lean"] is None and q["lean_label"] is None and q["lean_shown"] is False
    html = morning_page._decision_li(q)
    assert "blind: no lean shown" in html and "Lean:" not in html


def test_the_text_listing_shows_no_lean(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    code, _, out = run(main, capsys, "list")
    assert code == 0 and "the data favors it" not in out and "Lean" not in out


def test_show_and_pick_on_a_blind_row(main, capsys):
    assert add(main, capsys, "--blind")[0] == 0
    code, data, _ = run(main, capsys, "show", "Q1")
    assert code == 0 and "lean" not in data["question"]
    code, data, _ = run(main, capsys, "pick", "Q1", "b", "--window", "aa")
    assert code == 0
    assert data["lean"] is None and data["lean_label"] is None and data["matches_lean"] is None
    code, _, out = rule_and_resolve(main, capsys, "Q1", "b", agree=False)
    assert code == 0, out
    res = next(e for e in events(main) if e["type"] == "resolved")
    assert res["first_pick"] == "b" and res["first_pick_outcome"] == "correction"
    c = ladder_of(main, capsys)
    assert c["first_picks"] == 1 and c["blind_rulings"] == 1


def test_resolve_of_a_blind_row_writes_its_next_item(main, capsys):
    (main / "data" / "workstreams" / "alpha-work.md").write_text(WS_HEADER, encoding="utf-8")
    assert add(main, capsys, "--blind")[0] == 0
    code, data, out = rule_and_resolve(main, capsys, "Q1", "a")
    assert code == 0, out
    assert data["next_item"]["status"] == "written"
    assert data["lean_shown"] is False
    text = (main / "data" / "workstreams" / "alpha-work.md").read_text(encoding="utf-8")
    assert "Q1 ruled a: round" in text and "the owner builds it" in text
