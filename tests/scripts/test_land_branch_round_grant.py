"""An owner grant past the review-round cap (RULING Q104/Q105, Q127 2026-12-07).

land_branch refuses a branch with more than REVIEW_ROUND_CAP distinct reviewed trees and tells
the caller to register an owner question. When the owner rules "land it", the grant is read
back from the main checkout's questions.jsonl and the RULING line that resolved it. A grant
counts only when every condition holds: the question carries the
`review-round-cap-extension` topic, it is resolved, the RULING line still hashes to the
resolved record's line_hash, the line names `<branch> at <sha>` with sha a prefix of the tip
being landed, and the ruled option is a "land" option. A file of its own so it runs in seconds.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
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


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ruling(qid="Q127", option="A", names=f"{BRANCH} at 0ebf77fb"):
    return (f"RULING {qid} | option: {option} | reason: Nick, 2026-12-07 07:12, \"land it\": "
            f"land {names} as is; round 4 (no P0) is accepted past the 3-round cap "
            f"| window: job-search-70")


def build(tmp_path, *, rounds=4, line=None, topics=(TOPIC,), resolved=True, option="A",
          edit_after=None, options=OPTIONS, qid="Q127"):
    """main/ and wt/ under tmp_path; returns (tools, wt)."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / "tools").mkdir(parents=True)
    (wt / "tools").mkdir(parents=True)
    with (main / "tools" / lb.CROSS_LEDGER).open("w", encoding="utf-8") as fh:
        for t in TREES[:rounds]:
            fh.write(json.dumps({"model": "codex", "tree": t, "branch": BRANCH,
                                 "findings": [], "waived": False}) + "\n")
    line = ruling(qid, option) if line is None else line
    body = ["# Orchestration", "", "filler", line, "after"]
    wf = main / ORG
    wf.parent.mkdir(parents=True)
    written = list(body)
    if edit_after is not None:
        written[3] = edit_after
    wf.write_text("\n".join(written) + "\n", encoding="utf-8")
    events = [{"type": "asked", "id": qid, "owner": "org", "options": list(options),
               "not_answered": {"topics": list(topics), "reason": "r"}}]
    if resolved:
        events.append({"type": "resolved", "id": qid, "option": option, "file": ORG,
                       "line": 4, "line_hash": _sha(line)})
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    qf.parent.mkdir(parents=True)
    qf.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return main / "tools", wt


def check(tools, wt, tip=TIP):
    return lb.review_round_check(tools, wt, BRANCH, tip)


def refusal_text(n=4):
    return (f"{n} review rounds (distinct reviewed trees for {BRANCH} in the cross-model "
            f"ledger) exceed the cap of 3 (RULING Q104): run no further round; register one "
            "design question with `decision_write.py add` (RULING Q105)")


REFUSED = [
    ("no grant at all", dict(resolved=False, topics=())),
    ("grant for another branch", dict(line=ruling(names="other-branch at 0ebf77fb"))),
    ("branch name only as a prefix of another", dict(line=ruling(names=f"{BRANCH}-2 at 0ebf77fb"))),
    ("sha not a prefix of the tip", dict(line=ruling(names=f"{BRANCH} at 0ebf77fc"))),
    ("sha shorter than 7 hex", dict(line=ruling(names=f"{BRANCH} at 0ebf77"))),
    ("line edited after resolve", dict(edit_after=ruling().replace("as is", "as is, maybe"))),
    ("asked but not resolved", dict(resolved=False)),
    ("question without the topic", dict(topics=("some-other-topic",))),
    ("ruled option is not a land option", dict(option="C",
                                               line=ruling(option="C"))),
    ("land option label missing from options", dict(options=["A: shelve it", "B: land later"])),
]


@pytest.mark.parametrize("kw", [c[1] for c in REFUSED], ids=[c[0] for c in REFUSED])
def test_over_the_cap_without_a_valid_grant_is_refused_unchanged(tmp_path, kw):
    tools, wt = build(tmp_path, **kw)
    res = check(tools, wt)
    assert res["ok"] is False and res["rounds"] == 4
    assert res["problem"] == refusal_text()
    assert "grant" not in res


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
    monkeypatch.setattr(lb, "round_cap_grant", boom, raising=False)
    res = check(tools, wt)
    assert res["ok"] is True and res["rounds"] == rounds
    assert "grant" not in res and "problem" not in res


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
    qf = main / "data" / "run-manifest" / "questions.jsonl"
    qf.parent.mkdir(parents=True, exist_ok=True)
    qf.write_text(json.dumps({"type": "asked", "id": "Q127", "options": OPTIONS,
                              "not_answered": {"topics": [TOPIC]}}) + "\n"
                  + json.dumps({"type": "resolved", "id": "Q127", "option": "A", "file": ORG,
                                "line": 2, "line_hash": _sha(line)}) + "\n", encoding="utf-8")
    r = by_name(lb.check(main, ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["steps"]["review_rounds"]["grant"] == "Q127"
    assert not [x for x in r["refusals"] if "review rounds" in x]
    assert any("Q127" in n for n in r.get("notes", []))
    assert r["ready"] is True, r["refusals"]
