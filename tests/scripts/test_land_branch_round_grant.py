"""An owner grant past the review-round cap (RULING Q104/Q105, Q127 2026-12-07).

land_branch refuses a branch with more than REVIEW_ROUND_CAP distinct reviewed trees and tells
the caller to register an owner question. When the owner rules "land it", the grant is read
back from the MAIN checkout's questions.jsonl and the RULING line that resolved it. A grant
counts only when every condition holds:
  - the asked event's record_hash and question_hash verify, and the resolved event's
    record_hash verifies (decision_write's own seal predicates);
  - the resolved RULING line still hashes to its line_hash and lives under the main checkout's
    data/workstreams/ (no absolute path, `..` or symlink out);
  - the option the RULING line names equals the resolved option, and that option's label in the
    sealed asked record begins with "land";
  - the RULING line's reason holds exactly ONE `<name> at <hex>` and it is `<branch> at <sha>`,
    sha 7+ hex and a prefix of the tip being landed (r3 F2: two names refuse);
  - the question the owner READ binds it (r3 F1: the class is the asker's label, not the
    owner's): a `round-cap` class question's sealed text holds exactly one `<name> at <hex>` and
    it is this branch at a prefix of the tip; a question asked before that class (Q127, topic
    `review-round-cap-extension`) must name the branch in its sealed text.
A file of its own so it runs in seconds.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import decision_write as dw  # noqa: E402
import land_branch as lb  # noqa: E402
from test_land_branch import branch, by_name, gh_local_main, repo, sh  # noqa: E402,F401

BRANCH = "feat-x"
TIP = "0ebf77fb" + "1" * 32
TREES = ["%040x" % (i + 1) for i in range(5)]
ORG = "data/workstreams/orchestration.md"
TOPIC = "review-round-cap-extension"
OPTIONS = ["A: land it as is (accept round 4; I add it to the push line)",
           "B: one more design pass first",
           "C: shelve it until after the next build"]
BOARD = """# Sessions board

| Session | Owns now | Worktree | Status | Waiting on Nick? | Workstreams |
|---|---|---|---|---|---|
| **org** (job-search-zz) | landing order | none | ok | No | - |
"""


def ruling(qid="Q127", option="A", names=f"{BRANCH} at 0ebf77fb"):
    return (f"RULING {qid} | option: {option} | reason: Nick, 2026-12-07 07:12, \"land it\": "
            f"land {names} as is; round 4 (no P0) is accepted past the 3-round cap "
            f"| window: job-search-70")


LEGACY_Q = f"Branch {BRANCH} had 4 review rounds; what happens to it?"
CAP_Q = f"Branch {BRANCH} at 0ebf77fb had 4 review rounds, past the cap of 3. Land it?"


def asked_event(qid="Q127", options=OPTIONS, topics=(TOPIC,), cls="design-shape",
                question=LEGACY_Q):
    q = {"type": "asked", "id": qid, "owner": "org", "class": cls,
         "question": question, "options": list(options),
         "acts": "the org lands it or not", "usd": None}
    if topics:
        q["not_answered"] = {"topics": list(topics), "reason": "r"}
    q["question_hash"] = dw.question_hash(q)
    return dw.sealed(q)


def resolved_event(line, qid="Q127", option="A", file=ORG):
    return dw.sealed({"type": "resolved", "id": qid, "option": option, "file": file, "line": 4,
                      "line_hash": dw.sha(line)})


def write_events(main, events):
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    qf.parent.mkdir(parents=True, exist_ok=True)
    qf.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def build(tmp_path, *, rounds=4, line=None, topics=(TOPIC,), resolved=True, option="A",
          edit_after=None, options=OPTIONS, qid="Q127", tamper=None, file=ORG,
          cls="design-shape", question=LEGACY_Q):
    """main/ and wt/ under tmp_path, events sealed as decision_write writes them; `tamper`
    edits the (asked, resolved) events AFTER sealing. Returns (tools, wt)."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / "tools").mkdir(parents=True)
    (wt / "tools").mkdir(parents=True)
    sh(wt, "init", "-q")             # a landing worktree is a repo; this one has no main
    with (main / "tools" / lb.CROSS_LEDGER).open("w", encoding="utf-8") as fh:
        for t in TREES[:rounds]:
            fh.write(json.dumps({"model": "codex", "tree": t, "branch": BRANCH,
                                 "findings": [], "waived": False}) + "\n")
    line = ruling(qid, option) if line is None else line
    body = ["# Orchestration", "", "filler", line, "after"]
    if edit_after is not None:
        body[3] = edit_after
    wf = main / ORG
    wf.parent.mkdir(parents=True)
    wf.write_text("\n".join(body) + "\n", encoding="utf-8")
    asked = asked_event(qid, options, topics, cls, question)
    res = resolved_event(line, qid, option, file) if resolved else None
    if tamper:
        tamper(asked, res)
    write_events(main, [asked] + ([res] if res else []))
    return main / "tools", wt


def check(tools, wt, tip=TIP):
    return lb.review_round_check(tools, wt, BRANCH, tip)


def refusal_text(n=4):
    """The landing refusal: the count, then review_rounds' own design question (RULING Q105)."""
    return (f"{n} review rounds (distinct reviewed trees of the work on {BRANCH}, counted by "
            "lineage and patch-id) exceed the cap of 3 (RULING Q104): run no further round; "
            + lb.review_rounds.design_question(BRANCH, "0ebf77fb", n))


def _edit_options(asked, res):
    asked["options"][2] = "C: land it"           # no reseal: question_hash and record_hash break


def _edit_resolved_option(asked, res):
    res["option"] = "A"                          # no reseal: the resolved record_hash breaks


def _fabricated_hash(asked, res):
    res["record_hash"] = "0" * 64


def _resealed_options(asked, res):
    """record_hash resealed but question_hash left: the BOUND options no longer match."""
    asked["options"][2] = "C: land it"
    asked.update(dw.sealed({k: v for k, v in asked.items() if k != "record_hash"}))


REFUSED = [
    ("no question at all", dict(resolved=False, topics=())),
    ("a land ruling naming the branch at its tip on a non-cap question", dict(topics=())),
    ("another topic on a non-cap question", dict(topics=("some-other-topic",))),
    ("grant for another branch", dict(line=ruling(names="other-branch at 0ebf77fb"))),
    ("branch name only as a prefix of another", dict(line=ruling(names=f"{BRANCH}-2 at 0ebf77fb"))),
    ("sha not a prefix of the tip", dict(line=ruling(names=f"{BRANCH} at 0ebf77fc"))),
    ("sha shorter than 7 hex", dict(line=ruling(names=f"{BRANCH} at 0ebf77"))),
    ("line edited after resolve", dict(edit_after=ruling().replace("as is", "as is, maybe"))),
    ("asked but not resolved", dict(resolved=False)),
    ("ruled option is not a land option", dict(option="C", line=ruling(option="C"))),
    ("land option label missing from options", dict(options=["A: shelve it", "B: land later"])),
    # r3 F1: the question the owner read binds the grant.
    ("round-cap question naming another branch", dict(
        topics=(), cls="round-cap", question="Branch other-branch at 0ebf77fb had 4 rounds?")),
    ("round-cap question naming another sha", dict(
        topics=(), cls="round-cap", question=f"Branch {BRANCH} at 1234567 had 4 rounds?")),
    ("round-cap question naming no sha", dict(topics=(), cls="round-cap", question=LEGACY_Q)),
    ("round-cap question on another subject", dict(
        topics=(), cls="round-cap", question="Which order do the two branches land in?")),
    ("round-cap question naming two branches", dict(
        topics=(), cls="round-cap",
        question=f"Branch {BRANCH} at 0ebf77fb or other-branch at 1234567: land which?")),
    ("legacy topic question not naming the branch", dict(
        question="Branch had 4 review rounds; what happens to it?")),
    ("legacy topic question naming only a longer branch name", dict(
        question=f"Branch {BRANCH}-2 had 4 review rounds; what happens to it?")),
    # r3 F2: exactly one `<name> at <sha>` in the ruling.
    ("ruling naming two branches", dict(
        line=ruling(names=f"{BRANCH} at 0ebf77fb; do not land other-branch at abcdef0"))),
    ("ruling naming the branch twice", dict(
        line=ruling(names=f"{BRANCH} at 0ebf77fb or {BRANCH} at 0ebf77fb1"))),
    # F1: seals.
    ("options edited after asking", dict(option="C", line=ruling(option="C"),
                                         tamper=_edit_options)),
    ("options edited, record resealed, question_hash stale",
     dict(option="C", line=ruling(option="C"), tamper=_resealed_options)),
    ("resolved option edited after resolve", dict(option="C", line=ruling(option="A"),
                                                  tamper=_edit_resolved_option)),
    ("fabricated resolved row with a wrong hash", dict(tamper=_fabricated_hash)),
]


@pytest.mark.parametrize("kw", [c[1] for c in REFUSED], ids=[c[0] for c in REFUSED])
def test_over_the_cap_without_a_valid_grant_is_refused_unchanged(tmp_path, kw):
    tools, wt = build(tmp_path, **kw)
    res = check(tools, wt)
    assert res["ok"] is False and res["rounds"] == 4
    assert res["problem"] == refusal_text()
    assert "grant" not in res


def test_an_unsealed_row_is_refused_even_when_everything_else_holds(tmp_path):
    """The same events as a valid grant, written without record_hash or question_hash."""
    tools, wt = build(tmp_path)
    qf = tools.parent / "data" / "run-manifest" / "questions.jsonl"
    rows = [json.loads(l) for l in qf.read_text().splitlines()]
    for r in rows:
        r.pop("record_hash", None)
        r.pop("question_hash", None)
    write_events(tools.parent, rows)
    assert "grant" not in check(tools, wt)


# ---------------------------------------------------------------- F2: the RULING file
def _outside_file(tmp_path, line):
    out = tmp_path / "elsewhere" / "orchestration.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"# x\n{line}\n", encoding="utf-8")
    return out


def _main_line_differs(tools):
    """Main's own orchestration.md does not carry the grant line."""
    (tools.parent / ORG).write_text("# Orchestration\nno ruling here\n", encoding="utf-8")


def test_an_absolute_ruling_path_is_refused(tmp_path):
    out = _outside_file(tmp_path, ruling())
    tools, wt = build(tmp_path, file=str(out))
    _main_line_differs(tools)
    assert "grant" not in check(tools, wt)


def test_a_dotdot_ruling_path_is_refused(tmp_path):
    out = _outside_file(tmp_path, ruling())
    rel = os.path.relpath(out, tmp_path / "main")
    assert rel.startswith("..")
    tools, wt = build(tmp_path, file=rel)
    _main_line_differs(tools)
    assert "grant" not in check(tools, wt)


def test_a_symlink_out_of_workstreams_is_refused(tmp_path):
    out = _outside_file(tmp_path, ruling())
    tools, wt = build(tmp_path, file="data/workstreams/linked.md")
    (tools.parent / "data" / "workstreams" / "linked.md").symlink_to(out)
    _main_line_differs(tools)
    assert "grant" not in check(tools, wt)


def test_a_path_in_main_but_outside_workstreams_is_refused(tmp_path):
    tools, wt = build(tmp_path, file="notes.md")
    (tools.parent / "notes.md").write_text(f"{ruling()}\n", encoding="utf-8")
    _main_line_differs(tools)
    assert "grant" not in check(tools, wt)


def test_decision_write_check_reports_an_outside_ruling_path_without_crashing(tmp_path):
    out = _outside_file(tmp_path, ruling())
    tools, _ = build(tmp_path, file=str(out))
    main = tools.parent
    (main / ".git").mkdir()
    p = dw.paths(main)
    res, rc = dw.cmd_check(p)
    assert rc == 1
    assert any(x.startswith("Q127: ruling line changed or missing") for x in res["problems"])


# ---------------------------------------------------------------- valid grants
def test_a_later_commit_on_the_branch_voids_the_grant(tmp_path):
    tools, wt = build(tmp_path)
    res = check(tools, wt, tip="1234567" + "0" * 33)
    assert res["ok"] is False and "grant" not in res


def test_no_trusted_main_means_no_grant(tmp_path):
    _, wt = build(tmp_path)
    with (wt / "tools" / lb.CROSS_LEDGER).open("w") as fh:
        for t in TREES[:4]:
            fh.write(json.dumps({"tree": t, "branch": BRANCH}) + "\n")
    res = lb.review_round_check(None, wt, BRANCH, TIP)
    assert res["ok"] is False and "grant" not in res


def test_a_valid_grant_lands_past_the_cap(tmp_path):
    tools, wt = build(tmp_path)
    res = check(tools, wt)
    assert res["ok"] is True and res["rounds"] == 4 and res["grant"] == "Q127"
    assert "problem" not in res
    assert "Q127" in res["note"] and "cap of 3" in res["note"]


def test_a_round_cap_class_question_with_no_topic_grants(tmp_path):
    """A plain Q105 question asked with --class round-cap naming the branch at its tip."""
    tools, wt = build(tmp_path, topics=(), cls="round-cap", question=CAP_Q)
    assert check(tools, wt)["grant"] == "Q127"


def test_a_round_cap_question_with_a_full_sha_grants(tmp_path):
    tools, wt = build(tmp_path, topics=(), cls="round-cap",
                      question=f"Branch {BRANCH} at {TIP} had 4 review rounds. Land it?")
    assert check(tools, wt)["grant"] == "Q127"


def test_the_refusal_names_the_round_cap_class_command(tmp_path):
    tools, wt = build(tmp_path, resolved=False)
    assert "decision_write.py add --owner org --class round-cap" in check(tools, wt)["problem"]


def test_a_grant_whose_line_moved_still_counts(tmp_path):
    """decision_write's own check finds the RULING line by prefix and hash, not by line
    number (lines are inserted above it in the org file); the grant reads it the same way."""
    tools, wt = build(tmp_path)
    wf = tools.parent / ORG
    wf.write_text("inserted\n" + wf.read_text(encoding="utf-8"), encoding="utf-8")
    assert check(tools, wt)["grant"] == "Q127"


def test_a_full_length_sha_grant_counts(tmp_path):
    tools, wt = build(tmp_path, line=ruling(names=f"{BRANCH} at {TIP}"))
    assert check(tools, wt)["grant"] == "Q127"


@pytest.mark.parametrize("rounds", [0, 3])
def test_at_or_under_the_cap_needs_no_grant_lookup(tmp_path, monkeypatch, rounds):
    tools, wt = build(tmp_path, rounds=rounds)

    def boom(*a, **k):
        raise AssertionError("grant looked up under the cap")
    monkeypatch.setattr(lb.review_rounds, "round_cap_grant", boom)
    res = check(tools, wt)
    assert res["ok"] is True and res["rounds"] == rounds
    assert "grant" not in res and "problem" not in res


# ---------------------------------------------------------------- end to end, through the CLI
def dwcli(main, *argv):
    r = subprocess.run([sys.executable, str(TOOLS / "decision_write.py"), "--repo-root",
                        str(main), *argv], capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None), r.stderr


def cli_main(tmp_path):
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    (main / "tools").mkdir()
    ws = main / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "orchestration.md").write_text("# Workstream: orchestration\n", encoding="utf-8")
    board = main / "output" / "overnight-merge-back"
    board.mkdir(parents=True)
    (board / "SESSIONS.md").write_text(BOARD, encoding="utf-8")
    with (main / "tools" / lb.CROSS_LEDGER).open("w", encoding="utf-8") as fh:
        for t in TREES[:4]:
            fh.write(json.dumps({"model": "codex", "tree": t, "branch": BRANCH}) + "\n")
    wt = tmp_path / "wt"
    (wt / "tools").mkdir(parents=True)
    sh(wt, "init", "-q")             # a landing worktree is a repo; this one has no main
    return main, wt


def ask_pick_resolve(main, question, *extra, qid, topic_args=(), cls="round-cap",
                     names=f"{BRANCH} at 0ebf77fb"):
    code, out, err = dwcli(main, "add", "--owner", "org", "--class", cls,
                           "--question", question, "--option", OPTIONS[0], "--option", OPTIONS[1],
                           "--acts", "the org lands it or not", "--predict", "A",
                           "--predict-reason", "the owner said land it",
                           "--rests-on", "data/workstreams/orchestration.md:1",
                           "--if-nothing", "the branch stays unlanded", "--group", "policy",
                           *extra)
    assert code == 0, (out, err)
    assert out["question"]["id"] == qid
    code, out, err = dwcli(main, "pick", qid, "A", "--window", "w1")
    assert code == 0, (out, err)
    wf = main / ORG
    wf.write_text(wf.read_text(encoding="utf-8") + "\n" + ruling(qid, "A", names) + "\n",
                  encoding="utf-8")
    code, out, err = dwcli(main, "resolve", qid, "--same-reason", *topic_args)
    assert code == 0, (out, err)


def test_end_to_end_a_non_cap_question_through_the_cli_does_not_grant(tmp_path):
    """Round-grant r2 F1: a land ruling naming the branch at its tip, on a question of another
    class with no cap topic, is not a round-cap grant."""
    main, wt = cli_main(tmp_path)
    ask_pick_resolve(main, "Which order do the two branches land in?", qid="Q1",
                     cls="design-shape")
    assert dwcli(main, "check")[0] == 0
    res = lb.review_round_check(main / "tools", wt, BRANCH, TIP)
    assert res["ok"] is False and "grant" not in res


def test_end_to_end_a_mislabeled_round_cap_question_through_the_cli_does_not_grant(tmp_path):
    """Round-grant r3 F1: --class round-cap on a question about another subject, with a land
    ruling that names the branch at its tip, is not a grant: the owner never read the branch."""
    main, wt = cli_main(tmp_path)
    ask_pick_resolve(main, "Which order do the two branches land in?", qid="Q1")
    res = lb.review_round_check(main / "tools", wt, BRANCH, TIP)
    assert res["ok"] is False and "grant" not in res


def test_end_to_end_a_round_cap_question_through_the_cli_grants(tmp_path):
    main, wt = cli_main(tmp_path)
    ask_pick_resolve(main, CAP_Q, qid="Q1")
    asked = [e for e in map(json.loads, (main / "data/run-manifest/questions.jsonl")
                            .read_text().splitlines()) if e["type"] == "asked"]
    assert "not_answered" not in asked[0]          # the shape `add` writes with no topic match
    assert dwcli(main, "check")[0] == 0
    res = lb.review_round_check(main / "tools", wt, BRANCH, TIP)
    assert res["ok"] is True and res["grant"] == "Q1"


def test_end_to_end_the_q127_shape_through_the_cli_grants(tmp_path):
    """Q120 recorded the curated topic; a later matching question is refused as already
    answered, re-asked with --why-not-answered, and carries the topic, as Q127 does."""
    main, wt = cli_main(tmp_path)
    ask_pick_resolve(main, "Allow a round 4 on another branch?", qid="Q1",
                     topic_args=("--topic", TOPIC, "--pattern", "round 4"),
                     cls="design-shape", names="other-branch at 0ebf77fb")
    q = "Branch feat-x had round 4 with no P0. Land it?"
    code, out, _ = dwcli(main, "add", "--owner", "org", "--class", "design-shape",
                         "--question", q, "--option", OPTIONS[0], "--option", OPTIONS[1],
                         "--acts", "x", "--predict", "A", "--predict-reason", "r",
                         "--rests-on", "data/workstreams/orchestration.md:1",
                         "--if-nothing", "y", "--group", "policy")
    assert code == 1 and out["code"] == "already_answered"
    ask_pick_resolve(main, q, "--why-not-answered", "Q1 covered another branch", qid="Q2",
                     cls="design-shape")
    asked = [e for e in map(json.loads, (main / "data/run-manifest/questions.jsonl")
                            .read_text().splitlines()) if e["type"] == "asked" and e["id"] == "Q2"]
    assert asked[0]["not_answered"]["topics"] == [TOPIC]
    res = lb.review_round_check(main / "tools", wt, BRANCH, TIP)
    assert res["ok"] is True and res["grant"] == "Q2"   # Q1 names another branch


def test_end_to_end_a_shelve_ruling_through_the_cli_does_not_grant(tmp_path):
    main, wt = cli_main(tmp_path)
    code, out, err = dwcli(main, "add", "--owner", "org", "--class", "round-cap",
                           "--question", "Branch feat-x at 0ebf77fb: land or shelve?",
                           "--option", OPTIONS[2], "--option", OPTIONS[1],
                           "--acts", "x", "--predict", "C", "--predict-reason", "r",
                           "--rests-on", "data/workstreams/orchestration.md:1",
                           "--if-nothing", "y", "--group", "policy")
    assert code == 0, (out, err)
    wf = main / ORG
    wf.write_text(wf.read_text(encoding="utf-8") + "\n" + ruling("Q1", "C") + "\n",
                  encoding="utf-8")
    assert dwcli(main, "resolve", "Q1", "--same-reason")[0] == 0
    res = lb.review_round_check(main / "tools", wt, BRANCH, TIP)
    assert res["ok"] is False and "grant" not in res


def test_check_carries_the_grant_into_the_report(repo):
    """End to end through check(): the main checkout is the repo root git resolves, the grant
    clears the round-cap refusal, and its note reaches the branch's notes."""
    wt, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    main = repo["root"]
    with (main / "tools" / lb.CROSS_LEDGER).open("a", encoding="utf-8") as fh:
        for t in TREES[:4]:
            fh.write(json.dumps({"model": "codex", "tree": t, "branch": "feat"}) + "\n")
    line = ruling(names=f"feat at {tip[:8]}")
    wf = main / ORG
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(f"# Orchestration\n{line}\n", encoding="utf-8")
    write_events(main, [asked_event(question="Branch feat had 4 review rounds; land it?"),
                        resolved_event(line)])
    r = by_name(lb.check(main, ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["steps"]["review_rounds"]["grant"] == "Q127"
    assert not [x for x in r["refusals"] if "review rounds" in x]
    assert any("Q127" in n for n in r.get("notes", []))
    assert r["ready"] is True, r["refusals"]
