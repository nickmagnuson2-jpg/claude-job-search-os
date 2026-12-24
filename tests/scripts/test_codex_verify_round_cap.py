"""codex_verify refuses a review round past the cap BEFORE it sends anything (brief 122026 S2).

The count is tools/review_rounds.py's (test_review_rounds.py holds its table); this file checks
the dispatch side: the refusal fires before `run`, exits ROUND_CAP_RC, prints the design
question, is skipped by --print-only (nothing is sent), and every new row records `head`.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests" / "scripts"))
from tools import codex_verify as cv  # noqa: E402
from tools import cross_model_gate as gate  # noqa: E402
from test_review_rounds import TABLE, commit, repo, sh  # noqa: E402,F401


@pytest.fixture
def no_dispatch(monkeypatch):
    sent = []
    monkeypatch.setattr(cv, "run", lambda *a, **k: sent.append(a) or {"status": "ok"})
    monkeypatch.setattr(cv, "missing_reviewer", lambda model: "")
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_unknown_paths", lambda root, paths: "")
    # The sweep refusal has its own table (test_codex_verify.py); here only the cap refuses.
    monkeypatch.setattr(cv, "refuse_without_sweep", lambda root, head, tree: "", raising=False)
    # So has the audit refusal (test_codex_verify_audit_and_claims.py).
    monkeypatch.setattr(cv, "refuse_without_audit", lambda root, paths, tree: "", raising=False)
    return sent


@pytest.mark.parametrize("name,build,refused", TABLE, ids=[t[0] for t in TABLE])
def test_main_refuses_before_dispatch(repo, no_dispatch, capsys, name, build, refused):
    rows, _ = build(repo)
    (repo / "tools").mkdir(exist_ok=True)
    ledger = gate.ledger_path(repo)
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))   # untracked: tree unchanged
    rc = cv.main(["--target", "t", "--repo-root", str(repo), "--model", "codex"])
    err = capsys.readouterr().err
    if refused:
        assert rc == cv.ROUND_CAP_RC
        assert no_dispatch == []
        assert "nothing sent" in err and "decision_write.py add --owner org" in err
    else:
        assert rc == 0 and len(no_dispatch) == 1
        assert "BLOCKED" not in err


def test_print_only_sends_nothing_so_is_not_refused(repo, no_dispatch):
    rows, _ = TABLE[0][1](repo)
    (repo / "tools").mkdir(exist_ok=True)
    gate.ledger_path(repo).write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert cv.main(["--target", "t", "--repo-root", str(repo), "--print-only"]) == 0


def test_refusal_reads_the_main_checkouts_ledger_too(tmp_path, repo, no_dispatch, capsys):
    """Rows mirrored only to main's ledger still count from a linked worktree."""
    rows, branch = TABLE[0][1](repo)
    (repo / "tools").mkdir(exist_ok=True)
    gate.ledger_path(repo).write_text("".join(json.dumps(r) + "\n" for r in rows))
    sh(repo, "checkout", "-q", "main")
    wt = tmp_path / "wt"
    sh(repo, "worktree", "add", "-q", str(wt), branch)
    assert cv.main(["--target", "t", "--repo-root", str(wt), "--model", "codex"]) \
        == cv.ROUND_CAP_RC
    assert no_dispatch == []


def test_reviewed_head_is_the_checked_out_commit(repo):
    assert cv.reviewed_head(repo) == sh(repo, "rev-parse", "HEAD")


def test_reviewed_head_is_none_outside_a_repo(tmp_path):
    assert cv.reviewed_head(tmp_path) is None


def test_every_row_records_the_reviewed_head(tmp_path, monkeypatch):
    from test_codex_verify import _git_repo, _model_only_fake
    _git_repo(tmp_path)
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert row["head"] == sh(tmp_path, "rev-parse", "HEAD")
