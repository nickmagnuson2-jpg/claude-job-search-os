#!/usr/bin/env python3
"""cross_model_gate.py refuses a check without --since (ws-rest codex-verify rank 1, 11-28;
ruled a guard file 2026-12-02 14:22).

Before: `--since` defaulted to 0.0, so a legacy (tree-less) ledger row recorded at ANY time
counted as fresh, and a direct gate call with no --since cleared a change no one reviewed
after it was made. The planted case below is exactly that: a review from 2000 covering a
path that changed today.

A new file, not new functions in test_cross_model_gate.py, so the install merges cleanly
with L5's fixture-only edits there (org overlap note, 2026-12-02).
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import cross_model_gate as g  # noqa: E402

PATH = "tools/career_scanner/scanner.py"
QUALIFYING = f"200\t40\t{PATH}\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("CODEX_VERIFY_WAIVE", raising=False)
    monkeypatch.delenv(g.PREVIEW_ENV, raising=False)


def _legacy_row(root, recorded="2000-01-01T00:00:00+00:00", paths=(PATH,)):
    p = g.ledger_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"recorded": recorded, "target": "an old review",
                             "report": "output/analysis/x.md", "paths": list(paths),
                             "findings": [], "waived": False, "model": "codex"}) + "\n")


def _main(root, numstat, *extra):
    f = root / "numstat.txt"
    f.write_text(numstat, encoding="utf-8")
    return g.main(["--repo-root", str(root), "--numstat", str(f), *extra])


def test_planted_unreviewed_change_is_refused_without_since(tmp_path, capsys):
    """RED on main: the 2000 review clears today's change, exit 0."""
    _legacy_row(tmp_path)
    rc = _main(tmp_path, QUALIFYING)
    assert rc == 2
    err = capsys.readouterr().err
    assert "BLOCKED" in err and "--since" in err


def test_the_refusal_does_not_depend_on_the_ledger(tmp_path, capsys):
    rc = _main(tmp_path, QUALIFYING)
    assert rc == 2
    assert "without --since" in capsys.readouterr().err


def test_a_non_qualifying_change_is_refused_too(tmp_path):
    """A call without --since is a misuse whatever the diff; fail closed."""
    assert _main(tmp_path, "3\t0\tdocs/usage.md\n") == 2


def test_with_since_the_old_review_is_stale_and_blocks(tmp_path):
    _legacy_row(tmp_path)
    assert _main(tmp_path, QUALIFYING, "--since", "1900000000") == 2


def test_with_since_a_fresh_review_still_clears(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)
    monkeypatch.setattr(g, "models_required", lambda tier: 1)
    _legacy_row(tmp_path, recorded="2099-01-01T00:00:00+00:00")
    assert _main(tmp_path, QUALIFYING, "--since", "1900000000") == 0


def test_the_waiver_path_needs_no_since(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_VERIFY_WAIVE", "test waiver")
    assert _main(tmp_path, QUALIFYING) == 0


def test_a_merge_chain_call_without_since_is_refused_before_the_chain_is_judged(
        tmp_path, monkeypatch, capsys):
    """Codex P2 r1 F1 (P0): with --base, main() judged the merge chain first and returned 0
    on a covered chain, so the refusal never ran. RED on the pre-F1 staged copy."""
    calls = []

    def covered_chain(*a, **k):
        calls.append(a)
        return g.Verdict(qualified=True, reason="is a chain of merge commits")

    monkeypatch.setattr(g, "check_chain", covered_chain)
    ns = tmp_path / "ns.txt"
    ns.write_text(QUALIFYING, encoding="utf-8")
    rc = g.main(["--repo-root", str(tmp_path), "--numstat", str(ns),
                 "--base", "b" * 40, "--tip", "c" * 40])
    assert rc == 2
    assert "without --since" in capsys.readouterr().err
    assert calls == []


def test_a_merge_chain_call_with_since_still_reaches_the_chain(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(g, "check_chain", lambda *a, **k: calls.append(a) or g.Verdict())
    ns = tmp_path / "ns.txt"
    ns.write_text(QUALIFYING, encoding="utf-8")
    assert g.main(["--repo-root", str(tmp_path), "--numstat", str(ns), "--since", "0",
                   "--base", "b" * 40, "--tip", "c" * 40]) == 0
    assert len(calls) == 1


def test_since_has_no_default():
    import inspect
    src = inspect.getsource(g.main)
    assert 'default=0.0' not in src
    assert '"--since", type=float, default=None' in src
