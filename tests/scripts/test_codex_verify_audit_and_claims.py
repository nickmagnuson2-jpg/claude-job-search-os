"""codex_verify sends no unaudited code, and records what a reviewer could not confirm (swarm
122326 S4). The clean-audit test is audit_pii_record.has_clean_record; this file checks when it
is asked for, that a refusal sends nothing, and that an UNPROVEN claim is stored, printed and
answerable with finding_write.py without ever blocking a push."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "scripts"))
import audit_pii_record as audit  # noqa: E402
import finding_write as fw  # noqa: E402
from test_review_rounds import commit, repo, row, sh, tree  # noqa: E402,F401
from tools import codex_verify as cv  # noqa: E402
from tools import cross_model_gate as gate  # noqa: E402

BRIEF = "# Swarm run 010126\n\nText.\n"


@pytest.fixture
def sent(monkeypatch):
    """Every earlier check passes, the sweep included; run() is recorded, not made."""
    calls = []
    monkeypatch.setattr(cv, "run", lambda *a, **k: calls.append(a) or {"status": "ok"})
    monkeypatch.setattr(cv, "missing_reviewer", lambda model: "")
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_unknown_paths", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_without_sweep", lambda root, head, t: "")
    return calls


@pytest.fixture
def work(repo):  # noqa: F811
    """Branch feat-x, one commit past main, output/ and the ledgers ignored."""
    commit(repo, ".gitignore", "output/\ntools/\n")
    sh(repo, "checkout", "-q", "-b", "feat-x")
    commit(repo, "f.txt", "work\n")
    (repo / "output" / "swarm-010126").mkdir(parents=True)
    (repo / "output" / "swarm-010126" / "brief.md").write_text(BRIEF)
    return repo


def clean(root, **extra):
    audit.append_row(root, {"kind": "audit", "verdict": "clean", "tree": tree(root), **extra})


def dispatch(root, *more, target="t"):
    return cv.main(["--target", target, "--repo-root", str(root), "--model", "codex", *more])


def _round_2_unaudited(r):
    clean(r)
    gate.append_row(r, row(r, "feat-x"))
    commit(r, "f.txt", "fix after round 1\n")


def _unreadable(r):
    clean(r)
    with (r / audit.LEDGER).open("a") as f:
        f.write("{not json\n")


def _dirty(r):
    clean(r)
    (r / "f.txt").write_text("edited after the audit\n")


def _staged(r):
    clean(r)
    (r / "new.txt").write_text("staged after the audit\n")
    sh(r, "add", "new.txt")


def _only_local_main(r):
    sh(r, "update-ref", "refs/remotes/origin/main", "main")
    sh(r, "checkout", "-q", "main")
    sh(r, "merge", "-q", "--ff-only", "feat-x")


def _on_main(r):
    sh(r, "checkout", "-q", "main")


def _on_main_dirty(r):
    _on_main(r)
    (r / "base.txt").write_text("edited\n")


def _no_main(r):
    sh(r, "branch", "-M", "main", "trunk")


FRAMED = f"Review. ===BRIEF START==={BRIEF}===BRIEF END==="
AUDIT = [
    # (name, setup, extra arguments, target, sent)
    ("no record", lambda r: None, [], "t", False),
    ("a clean record", clean, [], "t", True),
    ("a clean record, paths named", clean, ["--paths", "f.txt"], "t", True),
    ("no record, paths named", lambda r: None, ["--paths", "f.txt"], "t", False),
    ("another tree's record", lambda r: clean(r, tree="%040x" % 5), [], "t", False),
    ("a waiver", lambda r: clean(r, kind="waiver"), [], "t", False),
    ("a verdict that is not clean", lambda r: clean(r, verdict="dirty"), [], "t", False),
    ("an edit after the audit", _dirty, [], "t", False),
    ("a staged file after the audit", _staged, [], "t", False),
    ("an unreadable ledger", _unreadable, [], "t", False),
    ("round 2 on a fix nobody audited", _round_2_unaudited, [], "t", False),
    ("a commit only local main holds", _only_local_main, [], "t", False),
    ("no main to compare with", _no_main, [], "t", False),
    ("clean main", _on_main, [], "t", True),
    ("main with an edit, no paths", _on_main_dirty, [], "t", True),
    ("main with an edit, the path named", _on_main_dirty, ["--paths", "base.txt"], "t", False),
    ("a framed brief", lambda r: None, [], FRAMED, True),
    ("a framed brief from main with an edit", _on_main_dirty, [], FRAMED, True),
    ("a framed brief with a tracked path", lambda r: None, ["--paths", "f.txt"], FRAMED, False),
    ("output/ only", lambda r: None, ["--paths", "output/swarm-010126/brief.md"], "t", True),
    ("output/ and a tracked path", lambda r: None,
     ["--paths", "output/swarm-010126/brief.md", "f.txt"], "t", False),
    ("print only", lambda r: None, ["--print-only"], "t", True),
]


@pytest.mark.parametrize("name,setup,more,target,goes", AUDIT, ids=[t[0] for t in AUDIT])
def test_refuses_send_without_audit_pii_record(work, sent, capsys, name, setup, more, target,
                                               goes):
    setup(work)
    rc = dispatch(work, *more, target=target)
    err = capsys.readouterr().err
    assert len(sent) == int(goes)
    if goes:
        assert rc == 0 and "BLOCKED" not in err
    else:
        assert rc == cv.ROUND_CAP_RC
        assert "nothing sent" in err and "/audit-pii" in err
        assert "a framed brief sent with no --paths" in err and "gitignored files" in err
        assert ("could not be read" in err) is (name == "an unreadable ledger")


def test_a_covered_or_audited_review_gets_an_empty_refusal(work):
    """The text of a refusal, so "nothing to refuse" is "" and not None."""
    assert cv.refuse_without_audit(work, ["output/swarm-010126/brief.md"], tree(work)) == ""
    clean(work)
    assert cv.refuse_without_audit(work, [], tree(work)) == ""


def test_a_record_in_the_main_checkout_covers_its_worktree(work, sent, tmp_path):
    clean(work)
    sh(work, "checkout", "-q", "main")
    wt = tmp_path / "wt"
    sh(work, "worktree", "add", "-q", str(wt), "feat-x")
    assert dispatch(wt) == 0 and len(sent) == 1


def test_the_sweep_is_asked_for_before_the_audit(work, sent, monkeypatch, capsys):
    monkeypatch.setattr(cv, "refuse_without_sweep", lambda root, head, t: "SWEEP FIRST")
    assert dispatch(work) == cv.ROUND_CAP_RC
    assert "SWEEP FIRST" in capsys.readouterr().err and sent == []


@pytest.mark.parametrize("read", ["rev-parse", "check-ignore", "merge-base", "diff"])
def test_a_failed_git_read_counts_as_unpublished(work, monkeypatch, read):
    _on_main(work)
    paths = {"check-ignore": ["output/swarm-010126/brief.md"], "diff": ["base.txt"]}.get(read, [])
    if read == "check-ignore":
        sh(work, "checkout", "-q", "feat-x")
    assert cv.sends_unpublished_code(work, paths) is False
    real = cv._git
    monkeypatch.setattr(cv, "_git", lambda root, *a: None if a[0] == read else real(root, *a))
    assert cv.sends_unpublished_code(work, paths) is True


@pytest.mark.parametrize("in_repo", [True, False], ids=["inside a repo", "in no repo"])
def test_exit_128_means_no_tracked_code_only_outside_a_repo(work, tmp_path, monkeypatch, in_repo):
    """git exits 128 for both, so the folder decides (Codex round 1 F1, 2026-12-23)."""
    folder = work if in_repo else tmp_path / "plain"
    folder.mkdir(exist_ok=True)
    monkeypatch.setattr(cv, "_git",
                        lambda root, *a: subprocess.CompletedProcess(a, 128, "", "fatal"))
    assert cv.sends_unpublished_code(folder, []) is in_repo


# ---------------------------------------------------------------- UNPROVEN claims
CLAIMS = ["the cap holds", "the audit is read"]


def block(*verdicts, first=1):
    items = [{"claim": i, "verdict": v, "why": f"why {i}"} for i, v in enumerate(verdicts, first)]
    return f"## CLAIMS (machine-readable)\n{json.dumps(items)}\n\n"


VERDICTS = [
    # (name, the report's claims block, verdicts stored)
    ("both right", block("RIGHT", "RIGHT"), ["RIGHT", "RIGHT"]),
    ("one unproven", block("RIGHT", "UNPROVEN"), ["RIGHT", "UNPROVEN"]),
    ("lower case and spaces", block(" unproven ", "wrong reason"), ["UNPROVEN", "WRONG_REASON"]),
    ("a claim left out", block("RIGHT"), ["RIGHT", None]),
    ("a verdict nobody defined", block("RIGHT", "PROBABLY"), ["RIGHT", None]),
    ("no block", "", [None, None]),
    ("a block that does not parse", "## CLAIMS (machine-readable)\n[{\n\n", [None, None]),
    ("items that are not objects", '## Claims (machine-readable)\n[1, "x"]\n\n', [None, None]),
    ("a claim nobody sent", block("RIGHT", "RIGHT", "UNPROVEN"), ["RIGHT", "RIGHT"]),
    ("unproven, then right", block("UNPROVEN", "RIGHT") .replace(
        "]\n", ', {"claim": 1, "verdict": "RIGHT"}]\n'), ["UNPROVEN", "RIGHT"]),
    ("right, then unproven", block("RIGHT", "RIGHT").replace(
        "]\n", ', {"claim": "1", "verdict": "UNPROVEN"}]\n'), ["UNPROVEN", "RIGHT"]),
]


@pytest.mark.parametrize("name,text,want", VERDICTS, ids=[t[0] for t in VERDICTS])
def test_every_claim_sent_gets_its_verdict(tmp_path, name, text, want):
    report = tmp_path / "r.md"
    report.write_text(text + "## FINDINGS (machine-readable)\n[]\n")
    got = cv.parse_claims(report, CLAIMS)
    assert [c["verdict"] for c in got] == want
    assert [(c["claim"], c["text"]) for c in got] == [(1, CLAIMS[0]), (2, CLAIMS[1])]
    assert cv.has_findings_block(report) and cv.parse_findings(report) == []


UNPROVEN_2 = {"claim": 2, "text": "t", "verdict": "UNPROVEN", "why": ""}


@pytest.mark.parametrize("claims,taken,ids", [
    ([UNPROVEN_2], ["C2-claim"], ["C2"]),
    ([UNPROVEN_2], ["C2", "C2-claim"], ["C2-claim-claim"]),
    ([UNPROVEN_2, UNPROVEN_2], [], ["C2", "C2-claim"]),
], ids=["only the longer id is taken", "both are taken", "one number twice"])
def test_no_two_findings_of_a_row_share_an_id(claims, taken, ids):
    """finding_write.py addresses a finding by its id. Kept above the tests that run a whole
    review: a wrong loop condition ends here in a failure and there in an endless loop."""
    assert [f["id"] for f in cv.unproven_findings(claims, [{"id": t} for t in taken])] == ids


def review(root, monkeypatch, body, claims=CLAIMS, mode="verify", rc=0, write=True):
    """cv.run with only the model call faked: it writes `body` as its report."""
    report, real = root / "output" / "r.md", subprocess.run

    def fake(cmd, **kw):
        if isinstance(cmd, str) or kw.get("shell") or (cmd and cmd[0] == "git"):
            return real(cmd, **kw)
        if write:
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(body)
        return subprocess.CompletedProcess(cmd, rc, "ok", "")
    with monkeypatch.context() as m:
        m.setattr(cv.subprocess, "run", fake)
        out = cv.run(root, "t", ["f.txt"], "", report, None, False, mode=mode, claims=claims)
    return out, gate.read_ledger(root)[-1]


NONE = "## FINDINGS (machine-readable)\n[]\n"
ONE = '## FINDINGS (machine-readable)\n[{"id": "C2", "severity": "P1", "summary": "s"}]\n'
ROUNDS = [
    # (name, report, claims, mode, clean, unproven ids, claims with no verdict)
    ("all confirmed", block("RIGHT", "RIGHT") + NONE, CLAIMS, "verify", True, [], []),
    ("one unproven", block("RIGHT", "UNPROVEN") + NONE, CLAIMS, "verify", False, ["C2"], []),
    ("unproven beside a finding named C2", block("RIGHT", "UNPROVEN") + ONE, CLAIMS, "verify",
     False, ["C2-claim"], []),
    ("one wrong", block("RIGHT", "WRONG") + NONE, CLAIMS, "verify", False, [], []),
    ("no verdict on one", block("RIGHT") + NONE, CLAIMS, "verify", False, [], [2]),
    ("a finding, claims confirmed", block("RIGHT", "RIGHT") + ONE, CLAIMS, "verify", False, [],
     []),
    ("no claims sent", NONE, [], "verify", True, [], []),
    ("diverge withholds the claims", NONE, CLAIMS, "diverge", True, [], []),
]


@pytest.mark.parametrize("name,body,claims,mode,clean_,ids,silent", ROUNDS,
                         ids=[t[0] for t in ROUNDS])
def test_a_round_with_an_unanswered_claim_is_not_clean(work, monkeypatch, name, body, claims,
                                                       mode, clean_, ids, silent):
    out, stored = review(work, monkeypatch, body, claims, mode)
    assert out["clean"] is clean_
    assert [u.split(":")[0] for u in out["unproven_claims"]] == ids
    assert out["claims_without_verdict"] == silent
    assert ("claims" in stored) is (bool(claims) and mode == "verify")
    assert [f["id"] for f in stored["findings"] if "claim" in f] == ids
    assert out["findings"] == len(stored["findings"]) == out["open_findings"]


# ---------------------------------------------------------------- findings that must not be lost
F, C = "## FINDINGS (machine-readable)", "## CLAIMS (machine-readable)"
FOUND = '[{"id": "F1", "severity": "P0", "summary": "a header like `' + F + '` in prose"}]'
READS = [
    # (name, report, findings read, or None when they cannot be read)
    ("the marker quoted in prose first", f"If it writes `{F}` and no array\n\n"
     + block("RIGHT", "RIGHT") + f"{F}\n```json\n{FOUND}\n```\n", 1),
    ("findings before claims", f"{F}\n{FOUND}\n\n" + block("RIGHT", "RIGHT"), 1),
    ("no array, claims after it", f"{F}\n\n" + block("RIGHT", "RIGHT"), None),
    ("no array after the last marker", f"{F}\n{FOUND}\n\n{F}\nnone\n", None),
    ("a claims array under the findings marker", block("RIGHT", "RIGHT").replace(C, F), None),
    ("an array cut short", f"{F}\n" + FOUND[:-1] + "\n", None),
]


@pytest.mark.parametrize("name,body,want", READS, ids=[t[0] for t in READS])
def test_findings_are_read_or_the_row_says_they_were_not(work, monkeypatch, name, body, want):
    """Ledger row 3450 (2026-12-23): six findings in the report, none in the row, verified."""
    out, stored = review(work, monkeypatch, body)
    lost = want is None
    assert out["findings"] == len(stored["findings"]) == (want or 0)
    assert out["verified"] is stored["verified"] is (not lost)
    assert (out["status"] == "findings_unreadable") is lost
    assert stored.get("findings_unreadable", False) is lost
    assert out["clean"] is False


@pytest.mark.parametrize("body,rc", [("prose only\n", 0), (F + "\nnone\n", 1)],
                         ids=["no marker", "the model failed"])
def test_a_failed_run_is_not_called_unreadable(work, monkeypatch, body, rc):
    out, stored = review(work, monkeypatch, body, rc=rc)
    assert out["status"] == "run_failed" and "findings_unreadable" not in stored


def test_an_unproven_claim_is_stored_with_its_text_and_reason(work, monkeypatch):
    out, stored = review(work, monkeypatch, block("RIGHT", "UNPROVEN") + NONE)
    assert stored["claims"] == [
        {"claim": 1, "text": CLAIMS[0], "verdict": "RIGHT", "why": "why 1"},
        {"claim": 2, "text": CLAIMS[1], "verdict": "UNPROVEN", "why": "why 2"}]
    [f] = stored["findings"]
    assert f["summary"] == "UNPROVEN claim 2: the audit is read (why 2)"
    assert out["unproven_claims"] == ["C2: UNPROVEN claim 2: the audit is read (why 2)"]


@pytest.mark.parametrize("rc,write", [(0, False), (1, True)], ids=["no report", "model failed"])
def test_a_failed_run_is_not_clean_and_a_stale_report_answers_nothing(work, monkeypatch, rc,
                                                                      write):
    import os
    body = block("RIGHT", "RIGHT") + NONE
    old = work / "output" / "r.md"
    old.write_text(body)
    os.utime(old, (1, 1))
    out, stored = review(work, monkeypatch, body, rc=rc, write=write)
    assert out["clean"] is False
    assert [c["verdict"] for c in stored["claims"]] == (["RIGHT"] * 2 if write else [None] * 2)


def test_an_unproven_claim_is_answered_by_finding_write_and_blocks_no_push(work, monkeypatch):
    """The org's condition for storing it as a finding (2026-12-23)."""
    review(work, monkeypatch, block("RIGHT", "UNPROVEN") + NONE)
    assert [f["id"] for f in gate.open_findings(work)] == ["C2"]
    assert "UNPROVEN claim 2" in gate.summary(work)
    [c] = fw.collect(work, only_open=True)
    assert c["addr"] == "1.C2" and c["severity"] == "P2"
    assert gate.open_p0_against(work, {"f.txt"}) == []
    assert fw.collect(work, severity="P0") == []
    fw.set_disposition(work, "1.C2", "fixed", "proved: the named command printed 1")
    assert gate.open_findings(work) == []


def test_the_prompt_asks_for_a_verdict_on_each_claim_and_only_then(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    args = dict(repo_root=tmp_path, target="t", question="", report=tmp_path / "r.md",
                prior=None, paths=[], known_errors="")
    assert "## CLAIMS (machine-readable)" in cv.build_prompt(**args, claims=["c"], mode="verify")
    for claims, mode in ((None, "verify"), (["c"], "diverge")):
        assert "CLAIMS (machine-readable)" not in cv.build_prompt(**args, claims=claims, mode=mode)
