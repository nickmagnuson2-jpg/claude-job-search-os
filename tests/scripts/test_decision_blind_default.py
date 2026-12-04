"""`decision_write add` registers a question BLIND unless a lean is given (swarm-120326 L3).

The org's 07:45 note in data/workstreams/orchestration.md (2026-12-03, RULINGS G1, G2): "From now
on the org registers a question (add --blind --predict) before asking it in chat", and G2: the
past-ruling backfill runs after "the forward fix (blind by default in decision_write add)".

Before: an add with no --lean and no --blind refused lean_required on every class outside
BLIND_CLASSES, so blind had to be asked for. Now an add with no --lean stores no lean (lean and
lean_label None, lean_shown False) on any class, as `--blind` did; `--lean` is the flag that says
otherwise and stores a shown lean, as before. Everything else is unchanged: --blind with --lean and
a BLIND_CLASSES class with --lean are refused, a blank --lean is refused (never read as blind), and a
question whose lean was shown can never be re-asked blind, now on the default path too.
Tests named test_red_* fail on main's decision_write.py; the rest are controls that pass on both.
Generic fixtures only (public repo).
"""
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import decision_write as dw  # noqa: E402

CONTEXT = ["--rests-on", "data/facts.md:2", "--if-nothing", "the owner waits a day",
           "--group", "policy"]
LEAN = ["--lean", "a: the data favors it"]
QUESTION = "Which shape should the widget take?"


@pytest.fixture
def main(tmp_path):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "alpha-work.md").write_text("# Workstream: alpha-work\n", encoding="utf-8")
    (root / "data" / "facts.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    return root


def run(root, capsys, *argv):
    code = dw.main(["--repo-root", str(root), *argv])
    out, err = capsys.readouterr()
    try:
        data = json.loads(out) if out.strip() else None
    except ValueError:
        data = None
    return code, data, out + err


def add(root, capsys, *extra, cls="design-shape", question=QUESTION):
    usd = ["--usd", "1"] if cls == "spend" else []
    return run(root, capsys, "add", "--owner", "alpha-work", "--class", cls,
               "--question", question, "--option", "a: round", "--option", "b: square",
               "--acts", "the owner builds it", "--predict", "a", "--predict-reason", "r",
               *usd, *CONTEXT, *extra)


def store(root):
    return root / "data" / "run-manifest" / "questions.jsonl"


def events(root):
    return [json.loads(l) for l in store(root).read_text(encoding="utf-8").splitlines() if l.strip()]


def asked(root, qid):
    return next(e for e in events(root) if e.get("type") == "asked" and e["id"] == qid)


def rule_and_resolve(root, capsys, qid, option):
    f = root / "data" / "workstreams" / "alpha-work.md"
    f.write_text(f.read_text(encoding="utf-8")
                 + f"\nRULING {qid} | option: {option} | reason: because | window: aa\n",
                 encoding="utf-8")
    return run(root, capsys, "resolve", qid, "--same-reason")


# ---------------------------------------------------------------- red: blind by default
@pytest.mark.parametrize("cls", sorted(set(dw.CLASSES) - dw.BLIND_CLASSES))
def test_red_an_add_with_no_lean_is_blind_on_every_class(main, capsys, cls):
    code, data, out = add(main, capsys, cls=cls)
    assert code == 0, out
    q = asked(main, "Q1")
    assert q["class"] == cls
    assert q["lean"] is None and q["lean_label"] is None and q["lean_shown"] is False
    assert q["rests_on"] == ["data/facts.md:2"] and q["group"] == "policy"
    assert data["question"]["lean_shown"] is False


def test_red_a_default_blind_add_matches_an_explicit_blind_add(main, capsys, tmp_path):
    code, _, out = add(main, capsys)
    assert code == 0, out
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    (other / "data" / "workstreams").mkdir(parents=True)
    (other / "data" / "workstreams" / "alpha-work.md").write_text("# Workstream: alpha-work\n",
                                                                 encoding="utf-8")
    (other / "data" / "facts.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    code, _, out = add(other, capsys, "--blind")
    assert code == 0, out
    keys = ("class", "lean", "lean_label", "lean_shown", "rests_on", "if_nothing", "group", "by_date")
    assert {k: asked(main, "Q1")[k] for k in keys} == {k: asked(other, "Q1")[k] for k in keys}


def test_red_a_default_blind_dry_run_writes_nothing(main, capsys):
    code, data, out = add(main, capsys, "--dry-run")
    assert code == 0, out
    assert data["dry_run"] is True and data["question"]["lean_shown"] is False
    assert not store(main).exists()


def test_red_a_default_blind_ruling_counts_blind_in_the_ladder(main, capsys):
    code, _, out = add(main, capsys)
    assert code == 0, out
    code, _, out = rule_and_resolve(main, capsys, "Q1", "a")
    assert code == 0, out
    code, data, out = run(main, capsys, "check")
    assert code == 0, out
    rung = data["ladder"]["design-shape"]
    assert rung["blind_rulings"] == 1 and rung["shown_rulings"] == 0


def test_red_the_shown_lean_re_ask_guard_covers_the_default_path(main, capsys):
    code, _, out = add(main, capsys, *LEAN)
    assert code == 0, out
    assert asked(main, "Q1")["lean_shown"] is True
    code, _, out = rule_and_resolve(main, capsys, "Q1", "a")
    assert code == 0, out
    code, data, _ = add(main, capsys)
    assert code == 1 and data["code"] == "lean_already_shown" and data["existing"] == "Q1"
    assert [e["id"] for e in events(main) if e.get("type") == "asked"] == ["Q1"]


# ---------------------------------------------------------------- controls: pass on main too
@pytest.mark.parametrize("cls", sorted(set(dw.CLASSES) - dw.BLIND_CLASSES))
def test_a_lean_still_makes_the_question_shown(main, capsys, cls):
    code, data, out = add(main, capsys, *LEAN, cls=cls)
    assert code == 0, out
    q = asked(main, "Q1")
    assert q["class"] == cls
    assert q["lean"] == "a: the data favors it" and q["lean_label"] == "a"
    assert q["lean_shown"] is True


def test_an_explicit_blind_add_still_works(main, capsys):
    code, _, out = add(main, capsys, "--blind")
    assert code == 0, out
    q = asked(main, "Q1")
    assert q["lean"] is None and q["lean_shown"] is False


def test_blind_with_a_lean_is_still_refused(main, capsys):
    code, data, _ = add(main, capsys, "--blind", *LEAN)
    assert code == 1 and data["code"] == "lean_on_blind_class"
    assert not store(main).exists()


def test_a_blind_class_with_a_lean_is_still_refused(main, capsys):
    cls = sorted(dw.BLIND_CLASSES)[0]
    code, data, _ = add(main, capsys, *LEAN, cls=cls)
    assert code == 1 and data["code"] == "lean_on_blind_class"
    assert not store(main).exists()


@pytest.mark.parametrize("value", ["", "  "])
def test_a_blank_lean_is_refused_not_read_as_blind(main, capsys, value):
    code, data, _ = add(main, capsys, "--lean", value)
    assert code == 1 and data["code"] == "blank_field"
    assert not store(main).exists()


def test_a_lean_with_an_unknown_label_is_still_refused(main, capsys):
    code, data, _ = add(main, capsys, "--lean", "z: not an option")
    assert code == 1 and data["code"] == "bad_lean"
    assert not store(main).exists()
