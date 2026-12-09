"""The merge rescores pending rows a stale-goals scan left unscored (funnel-scan-1208).

A scan on stale goals.md lists every role with score None (target-drift-1106). Those rows
stay in the pending log, and role_queue_read sorts unscored rows first, so before this
change they sat ahead of every scored role at /standup until someone rescored them by
hand. The merge now scores them on the next scan whose goals are fresh, with the same
score_role and context the scan's own roles use. A stale scan still scores nothing.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools.career_scanner import scanner  # noqa: E402
from tools.career_scanner.dedup import role_key  # noqa: E402
from tools.career_scanner.scorer import (  # noqa: E402
    DEMO_NOTE, load_scoring_context, score_role)


def _ctx(tmp_path: Path, *, stale: bool, demo: bool = False) -> dict:
    ctx = load_scoring_context(tmp_path)
    return {**ctx, "goals_stale": stale, "goals_demo": demo,
            "target_titles": ["chief of staff", "strategy lead"],
            "target_industries": ["fintech"]}


def _role(n: int, score=None, title="Chief of Staff") -> dict:
    return {"title": f"{title} {n}", "company": f"Example Co {n}",
            "url": f"https://jobs.example/{n}", "department": "Operations",
            "description_plain": "operating cadence, planning, fintech", "score": score}


def _seed(tmp_path: Path, rows: list[dict]) -> None:
    (tmp_path / "data").mkdir(exist_ok=True)
    scanner.write_queue_payload(tmp_path, scanner._queue_payload(rows, rows, [], []))


def _pending(tmp_path: Path) -> list[dict]:
    return scanner.read_queue_payload(tmp_path)["new"]


# One row per case: (seeded scores, stale?, expected count of None after the merge)
CASES = [
    pytest.param([None, None, None], False, 0, id="fresh-scan-scores-all-3-leftovers"),
    pytest.param([None, None, None], True, 3, id="stale-scan-scores-nothing"),
    pytest.param([7, None], False, 0, id="fresh-scan-mixed"),
    pytest.param([7, 4], False, 0, id="fresh-scan-nothing-to-do"),
    pytest.param([], False, 0, id="empty-pending-log"),
]


@pytest.mark.parametrize("scores,stale,left", CASES)
def test_merge_rescoring_table(tmp_path, scores, stale, left):
    _seed(tmp_path, [_role(i, s) for i, s in enumerate(scores)])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=stale))
    pending = _pending(tmp_path)
    assert len(pending) == len(scores)
    assert sum(r.get("score") is None for r in pending) == left


def test_stale_scan_leaves_rows_untouched(tmp_path):
    rows = [_role(1), _role(2)]
    _seed(tmp_path, rows)
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=True))
    for r in _pending(tmp_path):
        assert r["score"] is None and "rescored_at" not in r


def test_a_scored_leftover_keeps_its_score_and_gets_no_stamp(tmp_path):
    # Org condition 1: the rescore never overwrites an existing score. 2 is not what
    # score_role gives this role, so a rescore would change it.
    kept = _role(1, score=2)
    ctx = _ctx(tmp_path, stale=False)
    assert score_role(kept, ctx) != 2
    _seed(tmp_path, [kept])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [], scoring_ctx=ctx)
    [p] = _pending(tmp_path)
    assert p["score"] == 2 and "rescored_at" not in p


def test_a_rescored_row_equals_a_freshly_scored_one(tmp_path):
    # One definition: the merge calls score_role with the scan's own context.
    row = _role(1)
    ctx = _ctx(tmp_path, stale=False)
    _seed(tmp_path, [row])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [], scoring_ctx=ctx)
    [p] = _pending(tmp_path)
    assert p["score"] == score_role(_role(1), ctx)
    assert isinstance(p["rescored_at"], str) and p["rescored_at"].endswith("+00:00")


def test_a_rescore_on_demo_goals_carries_the_demo_note(tmp_path):
    # The scan marks every role ranked on the demo goals file (O7); a rescored row too.
    _seed(tmp_path, [_role(1)])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=False, demo=True))
    [p] = _pending(tmp_path)
    assert p["goals_note"] == DEMO_NOTE and p["score"] is not None


def test_no_context_means_no_rescore(tmp_path):
    # write_role_queue (the public wrapper) and older callers pass no context.
    _seed(tmp_path, [_role(1)])
    scanner.write_role_queue(tmp_path, [], [], [])
    [p] = _pending(tmp_path)
    assert p["score"] is None and "rescored_at" not in p


def test_a_held_back_leftover_is_still_removed(tmp_path):
    held, kept = _role(1), _role(2)
    _seed(tmp_path, [held, kept])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(
            tmp_path, [], [], [], repeats=[{**held, "history": "they declined you"}],
            scoring_ctx=_ctx(tmp_path, stale=False))
    pending = _pending(tmp_path)
    assert [role_key(r) for r in pending] == [role_key(kept)]
    assert pending[0]["score"] is not None


def test_this_scans_new_roles_are_not_rescored(tmp_path):
    # The scan scored its own roles already; the merge touches only carried-over rows.
    _seed(tmp_path, [])
    new = _role(5, score=None)   # as a stale scan would have left it, then context flipped
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [new], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=False))
    [p] = _pending(tmp_path)
    assert p["score"] is None and "rescored_at" not in p


@pytest.mark.parametrize("has_targets", [
    pytest.param(False, id="no-targets-path"),
    pytest.param(True, id="scan-path"),
])
def test_scan_all_targets_passes_its_context_to_the_merge(tmp_path, monkeypatch, has_targets):
    # Both merge calls in scan_all_targets pass the scan's context; without this the
    # loop exists and nothing calls it with one.
    seen = []

    def fake_merge(repo_root, *a, **kw):
        seen.append(kw)
        return repo_root

    (tmp_path / "data").mkdir()
    monkeypatch.setattr(scanner, "_write_role_queue_locked", fake_merge)
    monkeypatch.setattr(scanner, "load_targets",
                        lambda root: [{"name": "Example Co", "ats": "greenhouse"}]
                        if has_targets else [])
    monkeypatch.setattr(scanner, "fetch_company_roles", lambda target, **kw: [])
    monkeypatch.setattr(scanner, "_flag_empty_boards", lambda *a, **k: None)
    monkeypatch.setenv("JOBSEARCH_LOCATION_CONFIG", str(tmp_path / "none.yaml"))
    scanner.scan_all_targets(tmp_path, dry_run=False)
    assert len(seen) == 1
    ctx = seen[0].get("scoring_ctx")
    assert isinstance(ctx, dict) and "goals_stale" in ctx


# Fable F1 (round 1, org ruling 2026-12-09): a stored leftover that score_role cannot
# score (a null title, department or team, as greenhouse.py's job.get("title", "") yields
# for a null key) must not stop the queue write. It keeps score None, says why on the
# row and on stderr, and every other row is still scored and written.
@pytest.mark.parametrize("field", ["title", "department", "team"])
def test_a_row_score_role_cannot_score_stays_unscored_and_the_queue_still_writes(
        tmp_path, capsys, field):
    bad = {**_role(1), field: None}
    good = _role(2)
    _seed(tmp_path, [bad, good])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=False))
    by_url = {r["url"]: r for r in _pending(tmp_path)}
    assert len(by_url) == 2
    b, g = by_url[bad["url"]], by_url[good["url"]]
    assert b["score"] is None and "rescored_at" not in b
    assert b["rescore_error"].startswith("AttributeError")
    assert g["score"] is not None and "rescore_error" not in g
    assert bad["url"] in capsys.readouterr().err


def test_a_later_good_rescore_clears_the_error(tmp_path):
    row = {**_role(1), "rescore_error": "AttributeError: old"}
    _seed(tmp_path, [row])
    with scanner._queue_lock(tmp_path):
        scanner._write_role_queue_locked(tmp_path, [], [], [],
                                         scoring_ctx=_ctx(tmp_path, stale=False))
    [p] = _pending(tmp_path)
    assert p["score"] is not None and "rescore_error" not in p
